package com.cyanhouse.shell

import android.content.Context
import android.net.ConnectivityManager
import android.os.Environment
import android.os.FileObserver
import android.util.Base64
import android.util.Log
import android.webkit.CookieManager
import androidx.work.Constraints
import androidx.work.CoroutineWorker
import androidx.work.ExistingPeriodicWorkPolicy
import androidx.work.NetworkType
import androidx.work.PeriodicWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.WorkerParameters
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit
import kotlin.concurrent.thread

/** A folder on the phone kept the same as the user's own folder of the
 *  Earth WebDAV drive (`https://PUBLIC_HOST/earth/`, EARTH.md "Documents
 *  and WebDAV"), both ways.
 *
 *  The work is rclone's: `rclone bisync`, run as a program. The APK carries
 *  it as `lib/arm64-v8a/librclone.so` (scripts/build_rclone.sh), since an app
 *  may only run programs from its native library folder. rclone goes out
 *  through RouteProxy (HTTPS_PROXY), so it takes the LAN way at home like
 *  the page, and never has to look up a name itself. It signs in with the
 *  page's login (the `diary_auth` cookie is `base64(user:token)`, which the
 *  drive takes as Basic).
 *
 *  When it runs:
 *  - a change in the phone's folder: ~10 s later (FileObserver; the app
 *    stays alive through AlarmService, so no service or notification here);
 *  - a change on the server: the "documents" counter of /api/version, the
 *    request AlarmService keeps open anyway (api/services/phone_sync.py),
 *    moves, and a new value starts a sync;
 *  - and every 15 minutes (WorkManager), in case the rest missed one.
 *
 *  Its settings are in the page's Settings (SettingsDialog's SyncRows): the
 *  page sends "sync.*" commands (Bridge) and gets the state as "sync".
 *
 *  Only what is marked "keep on phone" is synced: a folder's own rule, or the
 *  nearest above it, up to the user's folder itself (rule "", which is also
 *  the files loose at the top's) -- api/routers/phone_sync.py, rules chosen
 *  in the page's Documents tab, passed to rclone as filters. A folder made on the phone
 *  is marked kept by the app itself. When the rules change, a sync with the
 *  old ones runs first (so whatever the phone has is on the server), then
 *  the folders newly turned off are removed from the phone, then both sides
 *  are merged with the new rules. */
object Sync {
    private const val TAG = "Sync"
    private const val PREFS = "sync"
    private const val WORK = "earth-sync"
    /** Kept in the synced folder (and so on the server) so neither side is
     *  ever empty; hidden by the Documents tab (movie_prep.SERVER_FILES). */
    private const val MARKER = ".cyansync"

    data class State(
        val running: Boolean = false,
        val lastAt: Long = 0,
        val ok: Boolean? = null,
        // A status code, with what it needs after a "|" ("done|3"): the page
        // says it in the user's language (SettingsDialog, i18n sync_s_*).
        val message: String = "never",
        val log: String = "",
    )

    private val _state = MutableStateFlow(State())
    /** How far the run under way is, as rclone's stats say (every second):
     *  bytes and files sent either way, of how many it knows of so far. */
    private data class Progress(val bytes: Long = 0, val total: Long = 0, val files: Int = 0, val filesTotal: Int = 0)
    @Volatile private var progress = Progress()
    @Volatile private var toldAt = 0L
    private val bytesLine = Regex("""^Transferred:\s+([\d.]+)\s*([KMGTP]?i?B)\s*/\s*([\d.]+)\s*([KMGTP]?i?B),""")
    private val filesLine = Regex("""^Transferred:\s+(\d+)\s*/\s*(\d+),""")

    private fun bytesOf(n: String, unit: String): Long {
        val k = when (unit.firstOrNull()) { 'K' -> 1L shl 10; 'M' -> 1L shl 20; 'G' -> 1L shl 30; 'T' -> 1L shl 40; 'P' -> 1L shl 50; else -> 1L }
        return ((n.toDoubleOrNull() ?: 0.0) * k).toLong()
    }

    /** A line of rclone's stats block, if it is one: taken into [progress].
     *  True for every line of the block, which is kept out of the log. */
    private fun stats(line: String): Boolean {
        val t = line.trim()
        bytesLine.find(t)?.let { m ->
            val (b, bu, tot, tu) = m.destructured
            progress = progress.copy(bytes = bytesOf(b, bu), total = bytesOf(tot, tu))
            return true
        }
        filesLine.find(t)?.let { m ->
            progress = progress.copy(files = m.groupValues[1].toInt(), filesTotal = m.groupValues[2].toInt())
            return true
        }
        // The rest of the block, and nothing else (bisync's own messages are
        // looked for in the log).
        return t.isEmpty() || t.endsWith("INFO  :") || t.startsWith("* ") ||
            listOf("Checks:", "Deleted:", "Renamed:", "Elapsed time:", "Transferring:", "Errors:", "Server Side")
                .any { t.startsWith(it) }
    }
    val state: StateFlow<State> = _state
    private val lock = Mutex()
    // Runs the screen starts: they go on when the screen is closed.
    private val bg = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    @Volatile private var loaded = false

    private fun prefs(c: Context) = c.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun enabled(c: Context) = prefs(c).getBoolean("enabled", false)
    /** The phone folder, as picked in the page's Settings; none at first. */
    fun dir(c: Context): String? = prefs(c).getString("dir", null)
    fun needsStartOver(c: Context) = prefs(c).getBoolean("needsStartOver", false)
    /** Whether this sync and the share sheet's uploads (Outbox) use only
     *  Wi-Fi (or a cable), never mobile data. Off at first. */
    fun wifiOnly(c: Context) = prefs(c).getBoolean("wifiOnly", false)

    /** Whether the network now may be used for syncing and uploads. */
    fun netAllowed(c: Context): Boolean {
        val cm = c.getSystemService(ConnectivityManager::class.java) ?: return true
        val net = cm.activeNetwork ?: return false
        if (!wifiOnly(c)) return true
        val caps = cm.getNetworkCapabilities(net) ?: return false
        return caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_WIFI) ||
            caps.hasTransport(android.net.NetworkCapabilities.TRANSPORT_ETHERNET)
    }

    /** Outbox's network watch: the network may be used again. A sync held
     *  back for it (or for no network) runs now. */
    fun networkBack(c: Context) {
        val app = c.applicationContext
        load(app)
        if (enabled(app) && _state.value.message in setOf("wifi_only", "offline")) runNow(app)
    }

    fun configure(c: Context, enabled: Boolean, dir: String?) {
        val d = dir?.trim()?.trimEnd('/')?.ifEmpty { null }
        val e = prefs(c).edit().putBoolean("enabled", enabled && d != null).putString("dir", d)
        // Another folder: what was learnt about the last one does not hold.
        if (d != dir(c)) e.remove("rulesApplied").remove("seenDirs").remove("stamp")
        e.apply()
        apply(c)
    }

    /** A folder from the system's folder picker (a document tree) as a path
     *  rclone can use: the phone's own storage or an SD card; null for
     *  anything else (a cloud drive, an app's own documents). */
    fun pathOf(tree: android.net.Uri): String? {
        if (tree.authority != "com.android.externalstorage.documents") return null
        val id = runCatching { android.provider.DocumentsContract.getTreeDocumentId(tree) }.getOrNull() ?: return null
        val volume = id.substringBefore(':')
        val rel = id.substringAfter(':', "").trim('/')
        val base = if (volume == "primary") Environment.getExternalStorageDirectory().path else "/storage/$volume"
        return if (rel.isEmpty()) base else "$base/$rel"
    }

    /** Puts the schedule and the folder's watch in line with the settings. */
    fun apply(c: Context) {
        val app = c.applicationContext
        val wm = WorkManager.getInstance(app)
        if (enabled(app)) {
            val net = if (wifiOnly(app)) NetworkType.UNMETERED else NetworkType.CONNECTED
            val req = PeriodicWorkRequestBuilder<SyncWorker>(15, TimeUnit.MINUTES)
                .setConstraints(Constraints.Builder().setRequiredNetworkType(net).build())
                .build()
            // UPDATE: a change of the Wi-Fi setting reaches the schedule.
            wm.enqueueUniquePeriodicWork(WORK, ExistingPeriodicWorkPolicy.UPDATE, req)
        } else {
            wm.cancelUniqueWork(WORK)
        }
        watch(app)
        publish(app)
        // On or off: whether AlarmService still needs /api/version.
        AlarmService.recheck()
    }

    /** /api/version's "documents" counter, from AlarmService: a sync if
     *  it moved since the last good one. */
    fun serverStamp(c: Context, stamp: String) {
        val app = c.applicationContext
        if (!enabled(app) || stamp == prefs(app).getString("stamp", null)) return
        bg.launch { if (run(app)) prefs(app).edit().putString("stamp", stamp).apply() }
    }

    private const val SETTLE_MS = 10_000L
    /** How long a folder must stay empty (marker gone too) to be taken as
     *  emptied on purpose; see runLocked. */
    private const val SETTLE_EMPTY_MS = 10_000L
    private val observers = mutableListOf<FileObserver>()
    private var pending: Job? = null
    // Something changed while a sync ran: one more once it is done. rclone's
    // own writes count too, so a sync that brought files is followed by one
    // that finds nothing to do, and that is the end of it.
    @Volatile private var dirty = false

    /** A FileObserver sees one folder, not what is under it: one per folder,
     *  made again after every sync (rclone may have added folders). */
    private fun watch(app: Context) {
        synchronized(observers) {
            observers.forEach { it.stopWatching() }
            observers.clear()
            val root = File(dir(app) ?: return)
            if (!enabled(app) || !mayWrite(app) || !root.isDirectory) return
            val mask = FileObserver.CLOSE_WRITE or FileObserver.CREATE or FileObserver.DELETE or
                FileObserver.MOVED_FROM or FileObserver.MOVED_TO
            root.walkTopDown().onEnter { it == root || !it.name.startsWith(".") }.filter { it.isDirectory }.forEach { d ->
                observers += object : FileObserver(d, mask) {
                    override fun onEvent(event: Int, path: String?) = changed(app)
                }.also { it.startWatching() }
            }
        }
    }

    /** Something changed in the folder: sync once it has been quiet for a
     *  while; during a sync, once it is over. */
    private fun changed(app: Context) {
        if (_state.value.running) { dirty = true; return }
        pending?.cancel()
        pending = bg.launch { delay(SETTLE_MS); run(app) }
    }

    /** The page's "sync.set": enabled, dir and/or wifiOnly. Turning it on syncs at once. */
    fun set(c: Context, m: JSONObject) {
        if (m.has("wifiOnly")) {
            prefs(c).edit().putBoolean("wifiOnly", m.getBoolean("wifiOnly")).apply()
            Outbox.kick(c)
            networkBack(c)
        }
        val was = enabled(c)
        configure(c,
            if (m.has("enabled")) m.getBoolean("enabled") else was,
            if (m.has("dir")) m.optString("dir").ifEmpty { null } else dir(c))
        if (enabled(c) && (!was || m.has("dir"))) runNow(c)
    }

    /** Tells the page (SettingsDialog) the settings and the last sync. */
    fun publish(c: Context) {
        val app = c.applicationContext
        val s = stateNow(app)
        Bridge.emit("sync", JSONObject()
            .put("enabled", enabled(app)).put("dir", dir(app) ?: JSONObject.NULL)
            .put("mayWrite", mayWrite(app)).put("running", s.running).put("wifiOnly", wifiOnly(app))
            .apply {
                val p = progress
                if (s.running) put("bytes", p.bytes).put("total", p.total).put("files", p.files).put("filesTotal", p.filesTotal)
            }
            .put("ok", s.ok ?: JSONObject.NULL).put("at", s.lastAt)
            .put("code", s.message.substringBefore('|')).put("detail", s.message.substringAfter('|', "")))
    }

    /** Whether the app may write `dir` (shared storage needs "All files access"). */
    fun mayWrite(c: Context): Boolean = Environment.isExternalStorageManager()

    /** The page's login, `base64(user:token)`, from its cookie; remembered,
     *  so a sync with the WebView never loaded still has it. Main thread. */
    fun rememberLogin(c: Context): String? {
        val raw = runCatching { CookieManager.getInstance().getCookie("https://${Route.PUBLIC_HOST}/") }.getOrNull()
        val value = raw?.split(';')?.map { it.trim() }
            ?.firstOrNull { it.startsWith("diary_auth=") }
            ?.removePrefix("diary_auth=")?.trim('"')
            ?.replace("%3D", "=")?.replace("%2B", "+")?.replace("%2F", "/")
        val ok = value != null && runCatching {
            String(Base64.decode(value, Base64.DEFAULT), Charsets.UTF_8).contains(':')
        }.getOrDefault(false)
        if (ok) prefs(c).edit().putString("login", value).apply()
        return if (ok) value else prefs(c).getString("login", null)
    }

    private fun load(c: Context) {
        if (loaded) return
        loaded = true
        val p = prefs(c)
        if (p.contains("lastAt")) _state.value = State(
            lastAt = p.getLong("lastAt", 0),
            ok = p.getBoolean("lastOk", false),
            message = p.getString("lastMessage", "") ?: "",
            log = p.getString("lastLog", "") ?: "",
        )
    }

    /** [run] in the background, for the page's buttons. */
    fun runNow(c: Context, startOver: Boolean = false) {
        val app = c.applicationContext
        bg.launch { run(app, startOver) }
    }

    fun stateNow(c: Context): State { load(c); return _state.value }

    /** One `rclone bisync`, unless one is running already (then false at
     *  once). `startOver`: `--resync`, which merges both sides and deletes
     *  nothing -- the first run, after a change of folder, and after rclone
     *  lost track. Any thread. */
    suspend fun run(c: Context, startOver: Boolean = false): Boolean {
        val app = c.applicationContext
        load(app)
        if (!lock.tryLock()) return false
        try {
            dirty = false
            progress = Progress()
            _state.value = _state.value.copy(running = true)
            publish(app)
            val (ok, message, log) = withContext(Dispatchers.IO) { runLocked(app, startOver) }
            val now = System.currentTimeMillis()
            prefs(app).edit().putLong("lastAt", now).putBoolean("lastOk", ok)
                .putString("lastMessage", message).putString("lastLog", log).apply()
            _state.value = State(false, now, ok, message, log)
            return ok
        } finally {
            if (_state.value.running) _state.value = _state.value.copy(running = false)
            lock.unlock()
            watch(app)
            publish(app)
            if (dirty) { dirty = false; changed(app) }
        }
    }

    private suspend fun runLocked(app: Context, startOver: Boolean): Triple<Boolean, String, String> {
        val p = prefs(app)
        val dir = File(dir(app) ?: return Triple(false, "no_folder", ""))
        val bin = File(app.applicationInfo.nativeLibraryDir, "librclone.so")
        if (!bin.exists()) return Triple(false, "no_rclone", "")
        if (!mayWrite(app)) return Triple(false, "need_access", "")
        if (!online(app)) return Triple(false, "offline", "")
        if (!netAllowed(app)) return Triple(false, "wifi_only", "")
        val login = withContext(Dispatchers.Main) { rememberLogin(app) }
            ?: return Triple(false, "signed_out", "")
        // The one safety check of our own: the folder synced before is gone
        // (an SD card out, a folder deleted whole). Made again empty, it
        // would look like everything was deleted; nothing runs until it is
        // back, or Start over makes it again from the server.
        if (!dir.isDirectory) {
            if (p.getString("syncedDir", null) == dir.path && !startOver) return Triple(false, "phone_missing|$dir", "")
            if (!dir.mkdirs()) return Triple(false, "cannot_create|$dir", "")
        }

        // The folder may be emptied, only not removed (above): a side with no
        // file at all makes rclone stop, so MARKER is always there. A file
        // manager's "delete all" leaves it (it is hidden). Gone along with
        // every file, the folder may only look empty for a moment (a card or
        // storage not ready): it must still be empty SETTLE_EMPTY_MS later
        // for the sync to take it as emptied by the user and go on.
        val marker = File(dir, MARKER)
        if (!startOver && p.getString("syncedDir", null) == dir.path && !marker.exists() && noFiles(dir)) {
            Log.i(TAG, "folder empty, marker gone: waiting before taking it as emptied")
            delay(SETTLE_EMPTY_MS)
            if (!dir.isDirectory) return Triple(false, "phone_missing|$dir", "")
            if (noFiles(dir) && !marker.exists()) Log.i(TAG, "still empty: emptied on purpose")
        }
        runCatching { marker.createNewFile() }

        // Which way to the server: the same decision the page uses.
        Route.start(app)
        withTimeoutOrNull(5000) { Route.decisions.first { it > 0 } }

        // No Documents for this user any more (doc_allocation 0): the sync is
        // switched off, the schedule cancelled -- and turned on again, it is
        // off again here, at the run that follows at once.
        if (hasDocuments(login) == false) {
            Log.i(TAG, "no Documents for this user: sync switched off")
            p.edit().putBoolean("enabled", false).apply()
            withContext(Dispatchers.Main) { apply(app) }
            return Triple(false, "no_documents", "")
        }

        // Which folders the phone keeps: the rules as last applied (null:
        // never), and as the server has them now (unreachable: the last ones).
        val applied = p.getString("rulesApplied", null)?.let { rules(it) }
        var wanted = fetchRules(login) ?: applied ?: emptyMap()

        // Folders made on the phone since the last sync are kept, so they
        // reach the server. "Since the last sync": a folder the phone had
        // then and the server has turned off since is not made again.
        val seen = p.getString("seenDirs", null)?.let { list(it).toSet() } ?: emptySet()
        for (rel in newHere(dir, wanted, seen)) {
            Log.i(TAG, "made on the phone, kept: $rel")
            wanted = keepOnServer(login, rel) ?: return Triple(false, "keep_failed|$rel", "")
        }

        val result = if (applied == null || applied == wanted) {
            // Unchanged, or the first time with rules: a merge with them, which
            // deletes nothing.
            bisync(app, dir, bin, login, wanted, startOver || applied == null)
        } else {
            // The rules changed: first a sync with the old ones, so everything
            // the phone has is on the server; only then remove what is now off.
            val (ok, message, log) = bisync(app, dir, bin, login, applied, startOver)
            if (!ok) return Triple(false, message, log)
            val removed = dropped(dir, applied, wanted).mapNotNull { rel -> removeLocal(dir, rel) } +
                if (top(applied) && !top(wanted)) removeTopFiles(dir) else emptyList()
            val (ok2, message2, log2) = bisync(app, dir, bin, login, wanted, startOver = true)
            val note = if (removed.isEmpty()) "" else "removed from the phone: ${removed.joinToString(", ")}\n"
            Triple(ok2, if (ok2) "applied" else message2, log + "\n" + note + log2)
        }
        if (result.first) p.edit().putString("rulesApplied", JSONObject(wanted as Map<*, *>).toString())
            .putString("seenDirs", JSONArray(dirsHere(dir)).toString()).apply()
        return result
    }

    /** Whether `dir` holds no file anywhere (folders aside). */
    private fun noFiles(dir: File): Boolean = dir.walkTopDown().none { it.isFile }

    private fun list(json: String): List<String> = runCatching {
        val a = JSONArray(json)
        List(a.length()) { a.getString(it) }.sorted()
    }.getOrDefault(emptyList())

    private fun rules(json: String): Map<String, Boolean> = runCatching {
        val o = JSONObject(json)
        o.keys().asSequence().associateWith { o.getBoolean(it) }.toSortedMap() as Map<String, Boolean>
    }.getOrDefault(emptyMap())

    /** Whether the phone keeps `rel`: its own rule or the nearest above's;
     *  none, not kept (as api/routers/phone_sync.py). */
    private fun kept(rules: Map<String, Boolean>, rel: String): Boolean {
        val parts = rel.split('/')
        for (i in parts.size downTo 1) rules[parts.take(i).joinToString("/")]?.let { return it }
        return rules[""] ?: false
    }

    private fun call(login: String, put: JSONObject? = null): Map<String, Boolean>? = runCatching {
        val b = Request.Builder().url(Net.url("/api/phone-sync")).header("Authorization", "Basic $login")
        if (put != null) b.put(put.toString().toRequestBody("application/json".toMediaType()))
        Net.client.newCall(b.build()).execute().use { r ->
            check(r.isSuccessful) { "HTTP ${r.code}" }
            rules(JSONObject(r.body!!.string()).getJSONObject("rules").toString())
        }
    }.onFailure { Log.w(TAG, "phone-sync rules: ${it.message}") }.getOrNull()

    /** Whether the user has Documents at all (/api/me); null when it could
     *  not be asked -- then the sync goes on, and the server still decides. */
    private fun hasDocuments(login: String): Boolean? = runCatching {
        val req = Request.Builder().url(Net.url("/api/me")).header("Authorization", "Basic $login").build()
        Net.client.newCall(req).execute().use { r ->
            check(r.isSuccessful) { "HTTP ${r.code}" }
            val perms = JSONObject(r.body!!.string()).optJSONObject("permissions") ?: return@use null
            if (perms.has("documents")) perms.getBoolean("documents") else null
        }
    }.onFailure { Log.w(TAG, "me: ${it.message}") }.getOrNull()

    /** The server's rules, as paths in the user's own folder; null when it
     *  could not be asked. */
    private fun fetchRules(login: String) = call(login)

    /** Marks `rel` kept on the phone; the rules after, or null. */
    private fun keepOnServer(login: String, rel: String) =
        call(login, JSONObject().put("path", rel).put("keep", true).put("relative", true))

    /** The phone's folders (hidden ones aside), as paths in `dir`. */
    private fun dirsHere(dir: File): List<String> {
        val base = dir.path.trimEnd('/') + "/"
        return dir.walkTopDown().onEnter { it == dir || !it.name.startsWith(".") }
            .filter { it.isDirectory && it != dir && !it.name.startsWith(".") }
            .map { it.path.removePrefix(base) }.sorted().toList()
    }

    /** Folders on the phone the rules leave off that were not here at the
     *  last sync: made on the phone. The topmost of each. */
    private fun newHere(dir: File, rules: Map<String, Boolean>, seen: Set<String>): List<String> {
        val out = mutableListOf<String>()
        fun walk(f: File, rel: String) {
            f.listFiles()?.filter { it.isDirectory && !it.name.startsWith(".") }?.sortedBy { it.name }?.forEach { d ->
                val r = if (rel.isEmpty()) d.name else "$rel/${d.name}"
                if (kept(rules, r)) walk(d, r) else if (r !in seen) out += r
            }
        }
        walk(dir, "")
        return out
    }

    /** Folders on the phone the old rules kept and the new ones do not:
     *  to remove from the phone. The topmost of each. */
    private fun dropped(dir: File, old: Map<String, Boolean>, new: Map<String, Boolean>): List<String> {
        val out = mutableListOf<String>()
        fun walk(f: File, rel: String) {
            f.listFiles()?.filter { it.isDirectory && !it.name.startsWith(".") }?.forEach { d ->
                val r = if (rel.isEmpty()) d.name else "$rel/${d.name}"
                if (kept(old, r) && !kept(new, r)) out += r else walk(d, r)
            }
        }
        walk(dir, "")
        return out
    }

    /** Whether the files loose at the top are kept: their own rule, "". None
     *  (rules from before it had one): kept, as they always were then. */
    private fun top(rules: Map<String, Boolean>) = rules[""] ?: true

    /** The files loose at the top (MARKER and hidden ones aside), deleted
     *  from the phone only: no longer kept there. Their names. */
    private fun removeTopFiles(dir: File): List<String> =
        dir.listFiles()?.filter { it.isFile && !it.name.startsWith(".") }?.mapNotNull { f ->
            Log.i(TAG, "files at the top not kept on the phone any more: ${f.name}")
            if (f.delete()) f.name else null
        }.orEmpty()

    /** Deletes `rel` (a folder inside `dir`) from the phone only; its name
     *  if something was deleted. */
    private fun removeLocal(dir: File, rel: String): String? {
        if (rel.isEmpty() || rel.split('/').any { it.isEmpty() || it == "." || it == ".." }) return null
        val f = File(dir, rel)
        if (!f.exists() || !f.canonicalPath.startsWith(dir.canonicalPath + "/")) return null
        Log.i(TAG, "not kept on the phone any more: $rel")
        return if (f.deleteRecursively()) rel else null
    }

    /** rclone's filters for `rules`: the deepest rule first (rclone takes the
     *  first that matches), then the top's: everything else, or only MARKER
     *  (always: neither side may be empty). Rules from before the top had one
     *  kept the files loose there and no folder. */
    private fun filters(rules: Map<String, Boolean>): String = buildString {
        val special = setOf('\\', '*', '?', '[', ']', '{', '}')
        for ((rel, keep) in rules.entries.filter { it.key.isNotEmpty() }.sortedByDescending { it.key.count { c -> c == '/' } }) {
            val esc = rel.map { if (it in special) "\\$it" else "$it" }.joinToString("")
            append(if (keep) "+ " else "- ").append("/$esc/**\n")
        }
        when (rules[""]) {
            true -> append("+ /**\n")
            false -> append("+ /$MARKER\n- **\n")
            null -> append("+ /$MARKER\n+ /*\n- **\n")
        }
    }

    /** One `rclone bisync` of `dir`, with the folders `rules` keep. */
    private fun bisync(
        app: Context, dir: File, bin: File, login: String, rules: Map<String, Boolean>, startOver: Boolean,
    ): Triple<Boolean, String, String> {
        val p = prefs(app)
        val proxy = "http://127.0.0.1:${RouteProxy.start()}"

        // A first run, or another folder than the last one: merge both.
        val resync = startOver || p.getString("syncedDir", null) != dir.path || needsStartOver(app)
        val work = File(app.filesDir, "rclone").apply { mkdirs() }
        val conf = File(work, "rclone.conf").apply { if (!exists()) createNewFile() }
        clearStaleLocks(File(work, "bisync"))
        val args = mutableListOf(
            bin.path, "bisync", dir.path,
            ":webdav,url='https://${Route.PUBLIC_HOST}/earth/',vendor=rclone:",
            "--config", conf.path,
            "--cache-dir", File(app.cacheDir, "rclone").path,
            "--workdir", File(work, "bisync").path,
            "--header", "Authorization: Basic $login",
            "--create-empty-src-dirs",
            "--resilient", "--recover", "--max-lock", "5m",
            "--conflict-resolve", "newer", "--conflict-loser", "num",
            // None of rclone's safety stops (too many deletes, all files
            // changed): what goes from the server goes to the user's bin
            // (api/services/doc_bin.py). Its empty-side stop has no switch:
            // MARKER keeps a side from ever being empty.
            "--force",
            "--modify-window", "1s",
            // Android's own leftovers in shared storage.
            "--exclude", ".trashed-*", "--exclude", ".pending-*", "--exclude", ".thumbnails/**",
            // Stats every second, for the page's progress bar (stats()).
            "--stats", "1s", "--log-level", "INFO", "--color", "NEVER",
        )
        // A merge keeps, of a file that differs, the newer copy -- not the
        // phone's whatever its age (rclone's default), which overwrote edits
        // made on the server since the last sync.
        if (resync) args += listOf("--resync", "--resync-mode", "newer")
        // Rewritten only when it differs: bisync asks for --resync whenever
        // its filters change (runLocked runs one then).
        val filterFile = File(work, "filters.txt")
        val text = filters(rules)
        if (!filterFile.exists() || filterFile.readText() != text) filterFile.writeText(text)
        args += listOf("--filter-from", filterFile.path)

        val pb = ProcessBuilder(args).directory(work).redirectErrorStream(true)
        pb.environment().apply {
            put("HOME", app.filesDir.path)
            put("TMPDIR", app.cacheDir.path)
            put("HTTPS_PROXY", proxy)
            put("HTTP_PROXY", proxy)
            put("NO_PROXY", "")
            put("SSL_CERT_DIR", "/system/etc/security/cacerts")
        }
        Log.i(TAG, "bisync ${dir.path}${if (resync) " (resync)" else ""}")
        val lines = ArrayDeque<String>()
        val proc = runCatching { pb.start() }.getOrElse {
            return Triple(false, "failed|${it.message}", "")
        }
        val reader = thread(name = "rclone-out", isDaemon = true) {
            proc.inputStream.bufferedReader().forEachLine { line ->
                // Never keep the login in the log.
                val clean = line.replace(login, "***")
                if (stats(clean)) {
                    // Told the page at most every 1.5 s.
                    val now = System.currentTimeMillis()
                    if (now - toldAt > 1500) { toldAt = now; publish(app) }
                    return@forEachLine
                }
                synchronized(lines) { lines.addLast(clean); if (lines.size > 200) lines.removeFirst() }
                Log.d(TAG, clean)
            }
        }
        val finished = proc.waitFor(60, TimeUnit.MINUTES)
        if (!finished) proc.destroyForcibly()
        reader.join(2000)
        val log = synchronized(lines) { lines.joinToString("\n") }
        val code = if (finished) proc.exitValue() else -1

        if (code == 0) {
            p.edit().putString("syncedDir", dir.path).putBoolean("needsStartOver", false).apply()
            val changes = lines.count { "Copied" in it || "Deleted" in it }
            return Triple(true, if (changes == 0) "up_to_date" else "done|$changes", log)
        }
        // "Empty prior listing": the last sync saw one side empty, and bisync
        // never goes on from there by itself; a merge (deleting nothing) does.
        val needResync = ("--resync" in log && ("must run" in log || "Must run" in log || "cannot find prior" in log)) ||
            "Empty prior Path" in log
        if (needResync) p.edit().putBoolean("needsStartOver", true).apply()
        val why = when {
            !finished -> "too_long"
            "401" in log || "Unauthorized" in log -> "refused"
            // The drive's space check (api/services/quota.py): a write that
            // does not fit in the user's Documents is refused with a 403.
            "403 Forbidden" in log || ("403" in log && "Forbidden" in log) -> "no_space"
            needResync -> "lost_track"
            // rclone's safety checks: nothing was deleted anywhere.
            "Empty current Path1 listing" in log -> "phone_empty"
            "Empty current Path2 listing" in log -> "server_empty"
            "too many deletes" in log -> "too_many_deletes"
            // rclone's own words: no translation for those.
            else -> "failed|" + (lines.lastOrNull { "ERROR" in it || "NOTICE" in it }?.substringAfter(": ")?.take(160)
                ?: "exit $code")
        }
        return Triple(false, why, log)
    }

    /** bisync's lock files whose rclone is gone: a sync cut off (the app
     *  stopped or updated mid-run) leaves its lock, which makes the next one
     *  fail for 5 minutes (--max-lock). Only one sync runs at a time here
     *  (the lock in [run]), so a lock whose process is not alive is stale. */
    private fun clearStaleLocks(work: File) {
        work.listFiles { f -> f.name.endsWith(".lck") }?.forEach { lck ->
            val pid = runCatching { JSONObject(lck.readText()).optString("PID") }.getOrNull()
            val alive = !pid.isNullOrEmpty() && runCatching {
                File("/proc/$pid/cmdline").readText().contains("librclone")
            }.getOrDefault(false)
            if (!alive) {
                Log.i(TAG, "lock of a sync that is gone (pid $pid): removed")
                lck.delete()
            }
        }
    }

    private fun online(c: Context): Boolean {
        val cm = c.getSystemService(ConnectivityManager::class.java) ?: return true
        return cm.activeNetwork != null
    }

}

/** The 15-minute sync (light mode, and live mode's fallback). */
class SyncWorker(context: Context, params: WorkerParameters) : CoroutineWorker(context, params) {
    override suspend fun doWork(): Result {
        if (Sync.enabled(applicationContext)) Sync.run(applicationContext)
        return Result.success()
    }
}
