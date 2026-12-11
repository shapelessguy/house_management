package com.cyanhouse.shell

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.util.Base64
import android.util.Log
import androidx.core.app.NotificationCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.io.RandomAccessFile
import java.util.UUID

/** Files sent to CyanHouse from the share sheet (ShareActivity), uploaded
 *  in the background, one after the other, through the server's resumable
 *  uploads (/api/uploads, tus: api/services/uploads.py) -- the same the
 *  page's Images and Documents use, so the folder's rights are the
 *  server's to check (folder_access): a folder the user may not add to
 *  refuses the upload.
 *
 *  Each share is a batch: a folder of `outbox/` with the copied files and
 *  `batch.json`. A batch first waits for its destination (the page's
 *  ShareTarget: "share.go" / "share.cancel"); then its files go up, each
 *  removed once on the server. What was sent of a file is resumed after
 *  a lost connection or a restart of the app: the server says how much it
 *  has (HEAD).
 *
 *  It runs when there is something to send and the network may be used
 *  ([Sync.netAllowed]: Wi-Fi only, if so set), and again whenever the
 *  network changes. The app stays alive through AlarmService, so there is
 *  no service of its own; a notification shows the progress. */
object Outbox {
    private const val TAG = "Outbox"
    private const val CHANNEL = "uploads"
    private const val NOTE = 7301
    private const val CHUNK = 8 * 1024 * 1024
    /** A failed try (server away, not the network) is tried again after this. */
    private const val RETRY_MS = 2 * 60_000L

    data class Incoming(val file: File, val name: String, val mime: String, val modified: Long)

    private val bg = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Mutex()
    @Volatile private var again = false
    @Volatile private var started = false
    private var retry: Job? = null
    /** Why nothing is going up right now, for the page: "wifi", "offline",
     *  "signed_out", "server", or null. */
    @Volatile private var waiting: String? = null
    @Volatile private var sending = false

    private fun root(c: Context) = File(c.applicationContext.filesDir, "outbox").apply { mkdirs() }
    /** Where ShareActivity copies files before they are a batch. */
    fun inbox(c: Context) = File(root(c), ".incoming").apply { mkdirs() }

    // ---- batches ----------------------------------------------------------

    private fun batches(c: Context): List<File> =
        root(c).listFiles()?.filter { it.isDirectory && !it.name.startsWith(".") && File(it, "batch.json").isFile }
            ?.sortedBy { it.name }.orEmpty()

    private fun read(dir: File): JSONObject? = runCatching { JSONObject(File(dir, "batch.json").readText()) }.getOrNull()

    private fun write(dir: File, b: JSONObject) {
        val tmp = File(dir, "batch.json.tmp")
        tmp.writeText(b.toString())
        tmp.renameTo(File(dir, "batch.json"))
    }

    /** ShareActivity's files, as a new batch waiting for its destination;
     *  its id. Any thread but the main one. */
    fun receive(c: Context, files: List<Incoming>,
                id: String = "${System.currentTimeMillis()}-${UUID.randomUUID().toString().take(8)}"): String? {
        if (files.isEmpty()) return null
        val app = c.applicationContext
        // Its window was closed while the files were being copied.
        if (id in dropped) { files.forEach { it.file.delete() }; return null }
        val dir = File(root(app), id).apply { mkdirs() }
        val list = JSONArray()
        files.forEachIndexed { i, f ->
            val local = File(dir, "f$i")
            if (!f.file.renameTo(local)) { f.file.copyTo(local, true); f.file.delete() }
            list.put(JSONObject().put("local", local.name).put("name", f.name).put("mime", f.mime)
                .put("size", local.length()).put("modified", f.modified).put("offset", 0))
        }
        val media = files.all { it.mime.startsWith("image/") || it.mime.startsWith("video/") }
        write(dir, JSONObject().put("id", id).put("media", media).put("files", list))
        publish(app)
        return id
    }

    /** The page's "share.go": where batch `id` goes. */
    fun go(c: Context, m: JSONObject) {
        val app = c.applicationContext
        val dir = File(root(app), m.optString("id"))
        val b = read(dir) ?: return
        val area = m.optString("area")
        if (area != ":images" && area != ":documents") return
        if (area == ":images" && !b.optBoolean("media")) return   // only pictures and videos go to Images
        b.put("area", area).put("folder", m.optString("folder").trim('/')).remove("error")
        write(dir, b)
        publish(app)
        kick(app)
    }

    /** The page's "share.cancel": drops batch `id`. */
    fun cancel(c: Context, m: JSONObject) = drop(c, m.optString("id"))

    private val dropped = java.util.Collections.synchronizedSet(mutableSetOf<String>())

    /** Drops share `id`, unless it was sent on its way: its files, and any
     *  still being copied when they arrive. */
    fun drop(c: Context, id: String) {
        val app = c.applicationContext
        if (id.isEmpty() || hasFolder(app, id)) return
        dropped += id
        val dir = File(root(app), id)
        if (dir.parentFile == root(app)) dir.deleteRecursively()
        publish(app)
    }

    /** Whether share `id` was given its folder ("share.go"). */
    fun hasFolder(c: Context, id: String) = read(File(root(c.applicationContext), id))?.has("area") == true

    // ---- running ----------------------------------------------------------

    /** Once, from AlarmService or the app: listens to the network, and
     *  goes on with whatever was left. */
    fun start(c: Context) {
        val app = c.applicationContext
        if (started) return
        started = true
        // Leftovers of a share that was cut while copying.
        inbox(app).listFiles()?.filter { System.currentTimeMillis() - it.lastModified() > 3600_000 }?.forEach { it.delete() }
        // A share whose window went without an answer (the app was stopped
        // with it open): dropped, as if cancelled.
        batches(app).filter { d -> read(d)?.has("area") == false && System.currentTimeMillis() - d.lastModified() > 3600_000 }
            .forEach { it.deleteRecursively() }
        app.getSystemService(NotificationManager::class.java)?.createNotificationChannel(
            NotificationChannel(CHANNEL, "Uploads to CyanHouse", NotificationManager.IMPORTANCE_LOW))
        app.getSystemService(ConnectivityManager::class.java)?.registerDefaultNetworkCallback(
            object : ConnectivityManager.NetworkCallback() {
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = networkChanged(app)
                override fun onLost(network: Network) = networkChanged(app)
            })
        publish(app)
        kick(app)
    }

    private var lastNet: Boolean? = null

    /** The network changed: what waits for it goes now (the uploads, and
     *  the folder sync if it was held back for Wi-Fi). */
    private fun networkChanged(app: Context) {
        val ok = Sync.netAllowed(app)
        if (ok == lastNet) return
        lastNet = ok
        if (!ok) { publish(app); return }
        kick(app)
        Sync.networkBack(app)
    }

    /** Sends what is ready to go; a second call during a run makes one more after it. */
    fun kick(c: Context) {
        val app = c.applicationContext
        if (lock.isLocked) { again = true; return }
        bg.launch {
            if (!lock.tryLock()) { again = true; return@launch }
            try {
                do { again = false; runLocked(app) } while (again)
            } finally {
                sending = false
                lock.unlock()
                publish(app)
            }
        }
    }

    private class Stop(val why: String) : Exception(why)

    private suspend fun runLocked(app: Context) {
        retry?.cancel()
        val ready = batches(app).mapNotNull { d -> read(d)?.let { d to it } }.filter { it.second.has("area") }
        if (ready.isEmpty()) { waiting = null; note(app, null); return }
        if (!online(app)) { waiting = "offline"; note(app, "Waiting for a connection"); return }
        if (!Sync.netAllowed(app)) { waiting = "wifi"; note(app, "Waiting for Wi-Fi"); return }
        waiting = null
        sending = true
        publish(app)
        val total = ready.sumOf { (_, b) -> b.getJSONArray("files").let { a -> (0 until a.length()).count { !a.getJSONObject(it).optBoolean("done") } } }
        var sent = 0
        var failed = 0
        try {
            for ((dir, b) in ready) {
                val files = b.getJSONArray("files")
                for (i in 0 until files.length()) {
                    val f = files.getJSONObject(i)
                    if (f.optBoolean("done")) continue
                    note(app, "Uploading ${sent + 1} of $total", f.optString("name"))
                    try {
                        send(app, dir, b, f, sent + 1, total)
                        f.put("done", true)
                        File(dir, f.getString("local")).delete()
                        sent++
                    } catch (e: NoRoom) {
                        // Left out, the rest goes on; the original is still on the phone.
                        Log.w(TAG, "${f.optString("name")}: ${e.message}")
                        f.put("done", true)
                        File(dir, f.getString("local")).delete()
                        failed++
                        noRoom(app, f.optString("name"), e.message ?: "Not enough space")
                    } catch (e: Refused) {
                        // This batch cannot go where it was sent (no right to
                        // add there any more, the folder gone): what is left
                        // of it is dropped -- the originals are still on the
                        // phone -- and the notification says why.
                        Log.w(TAG, "${b.optString("area")}/${b.optString("folder")}: ${e.message}")
                        val left = (0 until files.length()).count { !files.getJSONObject(it).optBoolean("done") }
                        failed += left
                        refused(app, left, b.optString("folder").ifEmpty { b.optString("area").trim(':') }, e.message ?: "refused")
                        for (k in 0 until files.length()) files.getJSONObject(k).put("done", true)
                        break
                    }
                    write(dir, b)
                }
                if ((0 until files.length()).all { files.getJSONObject(it).optBoolean("done") }) dir.deleteRecursively()
            }
            waiting = null
            note(app, null)
            if (sent > 0) done(app, sent, failed)
        } catch (e: Stop) {
            waiting = e.why
            Log.i(TAG, "stopped: ${e.why}")
            note(app, when (e.why) {
                "signed_out" -> "Sign in to the app to go on"
                "wifi" -> "Waiting for Wi-Fi"
                "offline" -> "Waiting for a connection"
                else -> "The server did not answer; trying again soon"
            })
            if (e.why == "server") retry = bg.launch { delay(RETRY_MS); kick(app) }
        }
    }

    /** The batch's folder is not one it may go to (refused, gone). */
    private class Refused(message: String) : Exception(message)
    private class NoRoom(message: String) : Exception(message)

    /** One file up, from where the server has it to its end. */
    private fun send(app: Context, dir: File, b: JSONObject, f: JSONObject, n: Int, total: Int) {
        val local = File(dir, f.getString("local"))
        val size = local.length()
        var url = f.optString("upload").ifEmpty { null }
        var offset = 0L
        if (url != null) {
            offset = head(url)
            if (offset < 0) {
                // The server no longer knows it: finished already if all of it
                // had gone, else started again.
                if (f.optLong("offset") >= size && size > 0) return
                url = null; offset = 0
            }
        }
        if (url == null) {
            url = create(f, b, size)
            f.put("upload", url).put("offset", 0)
            write(dir, b)
        }
        var lastNote = 0L
        RandomAccessFile(local, "r").use { raf ->
            val buf = ByteArray(CHUNK)
            while (offset < size || size == 0L) {
                if (!Sync.netAllowed(app)) throw Stop(if (online(app)) "wifi" else "offline")
                raf.seek(offset)
                val len = raf.read(buf, 0, minOf(CHUNK.toLong(), size - offset).toInt()).coerceAtLeast(0)
                val req = Request.Builder().url(Net.url(url!!))
                    .header("Tus-Resumable", "1.0.0").header("Upload-Offset", offset.toString())
                    .patch(buf.toRequestBody("application/offset+octet-stream".toMediaType(), 0, len))
                    .build()
                val next = call(req) { r ->
                    when {
                        r.isSuccessful -> r.header("Upload-Offset")?.toLongOrNull() ?: (offset + len)
                        r.code == 409 -> r.header("Upload-Offset")?.toLongOrNull() ?: head(url!!)
                        r.code == 404 -> { f.remove("upload"); throw Stop("server") }
                        r.code == 403 -> throw Refused("HTTP 403")
                        else -> throw Stop("server")
                    }
                }
                offset = next
                f.put("offset", offset)
                if (size == 0L) break
                val now = System.currentTimeMillis()
                if (now - lastNote > 700) {
                    lastNote = now
                    note(app, "Uploading $n of $total", f.optString("name"), (offset * 100 / size).toInt())
                }
            }
        }
    }

    /** How much of an upload the server has; -1 when it does not know it. */
    private fun head(url: String): Long =
        call(Request.Builder().url(Net.url(url)).head().header("Tus-Resumable", "1.0.0").build()) { r ->
            if (r.code == 404) -1 else if (!r.isSuccessful) throw Stop("server")
            else r.header("Upload-Offset")?.toLongOrNull() ?: 0
        }

    /** Reserves the upload; its URL. A name the folder has already gets
     *  " (2)", " (3)"... as the page's uploads do not: a share never
     *  overwrites and never asks. */
    private fun create(f: JSONObject, b: JSONObject, size: Long): String {
        val name = f.getString("name")
        val dot = name.lastIndexOf('.').takeIf { it > 0 } ?: name.length
        for (k in 1..200) {
            val tryName = if (k == 1) name else "${name.substring(0, dot)} ($k)${name.substring(dot)}"
            fun m(key: String, v: String) = "$key ${Base64.encodeToString(v.toByteArray(), Base64.NO_WRAP)}"
            val meta = listOf(m("area", b.getString("area")), m("folder", b.optString("folder")),
                m("filename", tryName), m("lastModified", f.optLong("modified").toString())).joinToString(",")
            val req = Request.Builder().url(Net.url("/api/uploads"))
                .header("Tus-Resumable", "1.0.0").header("Upload-Length", size.toString())
                .header("Upload-Metadata", meta)
                .post(ByteArray(0).toRequestBody(null)).build()
            val url = call(req) { r ->
                when {
                    r.code == 201 -> r.header("Location") ?: throw Stop("server")
                    r.code == 409 -> null
                    r.code == 403 || r.code == 404 || r.code == 400 ->
                        throw Refused(runCatching { JSONObject(r.body!!.string()).optString("detail") }.getOrNull()
                            ?.ifEmpty { null } ?: "HTTP ${r.code}")
                    r.code == 413 -> throw Refused("too large")
                    // Not enough space (the user's allocation, or the disk):
                    // this file only -- a smaller one may still fit.
                    r.code == 507 -> throw NoRoom(runCatching { JSONObject(r.body!!.string()).optString("detail") }
                        .getOrNull()?.ifEmpty { null } ?: "Not enough space")
                    else -> throw Stop("server")
                }
            }
            if (url != null) return url
        }
        throw Refused("too many files of that name")
    }

    private fun <T> call(req: Request, read: (okhttp3.Response) -> T): T {
        val r = try { Net.client.newCall(req).execute() } catch (e: IOException) {
            Log.i(TAG, "network: ${e.message}")
            throw Stop("server")
        }
        return r.use {
            if (it.code == 401) throw Stop("signed_out")
            read(it)
        }
    }

    private fun online(c: Context): Boolean =
        c.getSystemService(ConnectivityManager::class.java)?.activeNetwork != null

    // ---- telling ----------------------------------------------------------

    /** Tells the page the batches waiting for a destination, and the queue. */
    fun publish(c: Context) {
        val app = c.applicationContext
        val pending = JSONArray()
        var files = 0
        var bytes = 0L
        for (d in batches(app)) {
            val b = read(d) ?: continue
            val list = b.getJSONArray("files")
            val left = (0 until list.length()).map { list.getJSONObject(it) }.filter { !it.optBoolean("done") }
            if (b.has("area")) {
                files += left.size
                bytes += left.sumOf { it.optLong("size") - it.optLong("offset") }
            } else {
                pending.put(JSONObject().put("id", b.getString("id")).put("media", b.optBoolean("media"))
                    .put("count", left.size).put("names", JSONArray(left.take(4).map { it.optString("name") }))
                    .put("bytes", left.sumOf { it.optLong("size") })
                    .put("error", b.optString("error").ifEmpty { null } ?: JSONObject.NULL))
            }
        }
        Bridge.emit("share", JSONObject().put("pending", pending).put("files", files).put("bytes", bytes)
            .put("sending", sending).put("waiting", waiting ?: JSONObject.NULL))
    }

    private fun tapIntent(app: Context) = PendingIntent.getActivity(app, NOTE,
        Intent(app, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK),
        PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)

    /** The ongoing notification; null takes it away. */
    private fun note(app: Context, title: String?, text: String? = null, percent: Int? = null) {
        val nm = app.getSystemService(NotificationManager::class.java) ?: return
        if (title == null) { nm.cancel(NOTE); return }
        val n = NotificationCompat.Builder(app, CHANNEL)
            .setSmallIcon(android.R.drawable.stat_sys_upload)
            .setContentTitle(title)
            .setContentText(text)
            .setOngoing(true).setOnlyAlertOnce(true).setSilent(true)
            .setContentIntent(tapIntent(app))
            .apply { if (percent != null) setProgress(100, percent, false) }
            .build()
        runCatching { nm.notify(NOTE, n) }
    }

    /** A file left out for want of space, and the server's words for it. */
    private fun noRoom(app: Context, name: String, why: String) {
        val nm = app.getSystemService(NotificationManager::class.java) ?: return
        runCatching {
            nm.notify(NOTE + 3, NotificationCompat.Builder(app, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_notify_error)
                .setContentTitle("Not uploaded: no space")
                .setContentText("$name · $why")
                .setStyle(NotificationCompat.BigTextStyle().bigText("$name\n$why"))
                .setAutoCancel(true).build())
        }
    }

    /** `count` files that could not go into `folder`, and why. */
    private fun refused(app: Context, count: Int, folder: String, why: String) {
        val nm = app.getSystemService(NotificationManager::class.java) ?: return
        runCatching {
            nm.notify(NOTE + 2, NotificationCompat.Builder(app, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_notify_error)
                .setContentTitle(if (count == 1) "1 file not uploaded to $folder" else "$count files not uploaded to $folder")
                .setContentText(why).setStyle(NotificationCompat.BigTextStyle().bigText("$why\nShare them again to pick another folder."))
                .setAutoCancel(true).build())
        }
    }

    private fun done(app: Context, sent: Int, failed: Int) {
        val nm = app.getSystemService(NotificationManager::class.java) ?: return
        val title = (if (sent == 1) "1 file uploaded to CyanHouse" else "$sent files uploaded to CyanHouse") +
            (if (failed > 0) " · $failed not" else "")
        runCatching {
            nm.notify(NOTE + 1, NotificationCompat.Builder(app, CHANNEL)
                .setSmallIcon(android.R.drawable.stat_sys_upload_done)
                .setContentTitle(title).setAutoCancel(true).setContentIntent(tapIntent(app)).build())
        }
    }
}
