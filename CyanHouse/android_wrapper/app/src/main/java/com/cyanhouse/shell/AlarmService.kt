package com.cyanhouse.shell

import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.media.AudioAttributes
import android.media.MediaPlayer
import android.media.RingtoneManager
import android.os.IBinder
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.time.LocalDate
import java.time.LocalDateTime
import java.time.LocalTime
import java.time.ZoneId
import java.util.concurrent.TimeUnit

/** Calendar alarms with the app closed. Always on (started by the app and
 *  at boot), a foreground service holding a wake lock, as Doze would
 *  otherwise stop it noticing anything.
 *
 *  It keeps one request open to the server, GET /api/version (held there
 *  until a counter moves, api/longpoll.py), and from it fetches the month's
 *  events again when the "calendar" counter moves, and starts the phone
 *  folder sync when "documents" does (Sync.kt). Events are also fetched
 *  every [RINGING_FETCH_MS] while ringing (a snooze or close made
 *  elsewhere), at once when the page says it made one, and every
 *  [IDLE_FETCH_MS] in any case (a new month). It checks them for a due
 *  alarm every second, by the same rules as react_ui's alarms.ts.
 *
 *  A due alarm rings here, and brings up the alarm window (AlarmActivity:
 *  only the alarm, over whatever is on screen or the lock screen, waking
 *  it), whose page snoozes or closes it. Brought up straight away when the
 *  app may draw over others (that permission also lets it start from the
 *  background); otherwise by a full-screen notification, which the system
 *  turns into the window with the screen off and shows as a banner with it on.
 *
 *  Also the morning glance: once a day, from [WEATHER_AT], the weather
 *  window (WeatherActivity: only the overview, never the app) is brought
 *  up -- behind the lock screen, there once it is unlocked. Without "display
 *  over other apps" it can't start from here, so the app's page is asked
 *  for its popup instead (WeatherPopup.tsx, the "weather" state).
 *  Both can be turned off on the phone (the page's Settings, "settings").
 *  So can the Apartment tab's notifications ("apartment", on unless turned
 *  off, as the others; only for a user with that tab, "apartment_tab").
 *  They come from the same /api/version request, no other: its "apartment"
 *  counter is the newest one's id, and what is newer than the last shown
 *  is fetched and shown as a notification, nothing more ([apartment]).
 *
 *  It asks the server only for what is wanted: no calendar alarms (turned
 *  off, or a user without the calendar tab, as the page says: "panels"),
 *  no events fetched; nor that and no Documents sync, no /api/version
 *  either. The weather glance needs neither. */
class AlarmService : Service() {
    companion object {
        private const val TAG = "AlarmService"
        private const val CHANNEL_SERVICE = "watcher"
        private const val CHANNEL_ALARM = "alarms"
        private const val CHANNEL_APARTMENT = "apartment"
        private const val NOTIF_SERVICE = 1
        private const val NOTIF_ALARM = 2
        private const val IDLE_FETCH_MS = 30 * 60 * 1000L
        private const val HOLD_S = 25
        private const val RINGING_FETCH_MS = 2 * 1000L
        private val WEATHER_AT: LocalTime = LocalTime.of(7, 0)

        private val _ringing = MutableStateFlow(false)
        /** Whether an alarm is ringing now: the alarm window is up meanwhile. */
        val ringing: StateFlow<Boolean> = _ringing

        @Volatile private var fetchNow = false
        /** Moves whenever what is wanted from the server may have changed. */
        private val wanted = MutableStateFlow(0L)

        /** Look again at what is wanted (settings, tabs, Documents sync). */
        fun recheck() { wanted.value = System.nanoTime() }

        /** Calendar alarms: on in Settings, and the user has the calendar
         *  tab (as long as the page has not said, taken as yes). */
        private fun alarmsWanted(c: Context) =
            prefs(c).getBoolean("alarms", true) && prefs(c).getBoolean("calendar_tab", true)

        /** Apartment notifications: on in Settings, and the user has the
         *  Apartment tab (as the page last said; no until it has). */
        private fun apartmentWanted(c: Context) =
            prefs(c).getBoolean("apartment", true) && prefs(c).getBoolean("apartment_tab", false)

        /** /api/version: for the alarms, the Apartment's notifications, or the Documents sync. */
        private fun versionsWanted(c: Context) = alarmsWanted(c) || apartmentWanted(c) || Sync.enabled(c)

        fun start(context: Context) {
            ContextCompat.startForegroundService(context, Intent(context, AlarmService::class.java))
        }

        /** Fetch again now: the page snoozed or closed an alarm. */
        fun lookAgain() { fetchNow = true }

        private fun prefs(context: Context) = context.getSharedPreferences("shell", Context.MODE_PRIVATE)

        /** The page's Settings changed `alarms`, `weather` and/or `apartment`. */
        fun settings(context: Context, change: JSONObject) {
            val edit = prefs(context).edit()
            for (key in listOf("alarms", "weather", "apartment")) if (change.has(key)) edit.putBoolean(key, change.getBoolean(key))
            edit.apply()
            emitSettings(context)
            recheck()
        }

        /** The page's "panels": the tabs the user may see (null: all). */
        fun panels(context: Context, m: JSONObject) {
            val visible = m.optJSONArray("visible")
            fun sees(tab: String) = m.isNull("visible") || visible == null ||
                (0 until visible.length()).any { visible.optString(it) == tab }
            val calendar = sees("calendar")
            val apartment = sees("apartment")
            val controls = sees("controls")
            val p = prefs(context)
            if (p.getBoolean("calendar_tab", true) == calendar && p.getBoolean("apartment_tab", false) == apartment &&
                p.getBoolean("controls_tab", false) == controls) return
            p.edit().putBoolean("calendar_tab", calendar).putBoolean("apartment_tab", apartment).putBoolean("controls_tab", controls).apply()
            Log.i(TAG, "calendar tab: $calendar, apartment tab: $apartment, controls tab: $controls")
            recheck()
        }

        private fun emitSettings(context: Context) {
            val p = prefs(context)
            Bridge.emit("settings", JSONObject().put("alarms", p.getBoolean("alarms", true)).put("weather", p.getBoolean("weather", true))
                .put("apartment", p.getBoolean("apartment", true)))
        }

        /** The weather window or the app's popup was closed. */
        fun weatherSeen() {
            Bridge.emit("weather", JSONObject().put("show", false))
            WeatherActivity.close()
        }
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var wakeLock: PowerManager.WakeLock? = null
    private var player: MediaPlayer? = null
    @Volatile private var events = JSONArray()

    override fun onCreate() {
        super.onCreate()
        Net.init()
        // The share sheet's uploads go on with the app closed (Outbox.kt).
        Outbox.start(this)
        Route.start(this)
        val nm = getSystemService(NotificationManager::class.java)
        nm.createNotificationChannel(NotificationChannel(CHANNEL_SERVICE, "Background watcher", NotificationManager.IMPORTANCE_LOW)
            .apply { description = "Keeps calendar alarms working while the app is closed" })
        nm.createNotificationChannel(NotificationChannel(CHANNEL_ALARM, "Calendar alarms", NotificationManager.IMPORTANCE_HIGH)
            .apply { description = "Brings the app up when a calendar alarm is due"; setSound(null, null) })
        nm.createNotificationChannel(NotificationChannel(CHANNEL_APARTMENT, "Apartment", NotificationManager.IMPORTANCE_HIGH)
            .apply { description = "News from the Apartment tab" })
        // Earth sync's own notification, from before it ran in here.
        nm.deleteNotificationChannel("sync")
        // Its type (specialUse) comes from the manifest.
        startForeground(NOTIF_SERVICE,
            NotificationCompat.Builder(this, CHANNEL_SERVICE)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle(getString(R.string.app_name))
                .setContentIntent(PendingIntent.getActivity(this, 0, Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
                .setOngoing(true)
                .build())
        wakeLock = getSystemService(PowerManager::class.java)
            .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "cyanshell:alarms")
            .apply { setReferenceCounted(false); acquire() }
        emitSettings(this)
        // Earth sync's watch of the phone folder lives as long as this does.
        Sync.apply(this)
        // Not on the day the app is installed, whatever the time.
        prefs(this).run { if (!contains("weather_day")) edit().putString("weather_day", LocalDate.now().toString()).apply() }
        scope.launch { loop() }
        scope.launch { watchVersions() }
        scope.launch { batteries() }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        scope.cancel()
        ring(emptyList())
        wakeLock?.release()
        super.onDestroy()
    }

    private suspend fun loop() {
        var fetchedAt = 0L
        while (true) {
            val now = System.currentTimeMillis()
            val alarms = alarmsWanted(this)
            if (!alarms) {
                // Nothing fetched; turned on again, at once.
                fetchNow = false
                fetchedAt = 0L
                events = JSONArray()
            } else if (fetchNow || now - fetchedAt >= if (_ringing.value) RINGING_FETCH_MS else IDLE_FETCH_MS) {
                fetchNow = false
                fetchedAt = now
                fetch()
            }
            val due = if (alarms) due(events, System.currentTimeMillis()) else emptyList()
            withContext(Dispatchers.Main) { ring(due); weather() }
            delay(1000)
        }
    }

    /** The Bluetooth devices' charge to CyanHouse (Batteries.kt): only with
     *  the Controls tab (publishing needs it) and "Nearby devices" granted. */
    private suspend fun batteries() {
        while (true) {
            if (prefs(this).getBoolean("controls_tab", false)) {
                try { Batteries.tick(this) } catch (e: Exception) { Log.i(TAG, "batteries: ${e.javaClass.simpleName}: ${e.message}") }
            }
            delay(Batteries.EVERY_MS)
        }
    }

    /** The one request kept open: /api/version, answered when a counter
     *  moves (or after [HOLD_S] s with nothing new). */
    private suspend fun watchVersions() {
        val held = Net.client.newBuilder().readTimeout(HOLD_S + 20L, TimeUnit.SECONDS).build()
        var tag: String? = null
        var calendar: Long? = null
        while (true) {
            if (!versionsWanted(this)) {
                Log.i(TAG, "version: not wanted, waiting")
                wanted.first { versionsWanted(this) }
                Log.i(TAG, "version: wanted again")
                tag = null
                calendar = null
            }
            try {
                val url = Net.url("/api/version?wait=$HOLD_S" + (tag?.let { "&since=$it" } ?: ""))
                held.newCall(Request.Builder().url(url).build()).execute().use { r ->
                    check(r.isSuccessful) { "HTTP ${r.code}" }
                    tag = r.header("X-Tag")
                    val v = JSONObject(r.body!!.string())
                    val cal = v.optLong("calendar", -1)
                    if (cal != calendar) { calendar = cal; fetchNow = true }
                    if (v.has("documents")) Sync.serverStamp(this, v.getLong("documents").toString())
                    apartment(v.optLong("apartment", -1))
                }
            } catch (e: Exception) {
                // Offline, signed out, the server restarting: ask again in a while.
                Log.i(TAG, "version: ${e.javaClass.simpleName}: ${e.message}")
                tag = null
                delay(15_000)
            }
        }
    }

    /** The Apartment's notifications newer than the last one shown, each as
     *  a notification and nothing more. The first time (or turned on again)
     *  only where things stand is noted: nothing from before is shown. */
    private fun apartment(latest: Long) {
        val p = prefs(this)
        if (!apartmentWanted(this) || latest < 0) {
            if (p.contains("apartment_seen")) p.edit().remove("apartment_seen").apply()
            return
        }
        val seen = p.getLong("apartment_seen", -1)
        if (seen < 0) { p.edit().putLong("apartment_seen", latest).apply(); return }
        if (latest <= seen) return
        try {
            Net.client.newCall(Request.Builder().url(Net.url("/api/apartment/notifications?after=$seen")).build()).execute().use {
                check(it.isSuccessful) { "HTTP ${it.code}" }
                val list = JSONObject(it.body!!.string()).getJSONArray("notifications")
                val nm = getSystemService(NotificationManager::class.java)
                var last = seen
                for (i in 0 until list.length()) {
                    val n = list.getJSONObject(i)
                    val id = n.getLong("id")
                    val body = n.optString("body")
                    nm.notify("apartment", id.toInt(), NotificationCompat.Builder(this, CHANNEL_APARTMENT)
                        .setSmallIcon(R.drawable.ic_launcher_foreground)
                        .setContentTitle(n.optString("title"))
                        .apply { if (body.isNotEmpty()) setContentText(body).setStyle(NotificationCompat.BigTextStyle().bigText(body)) }
                        // Opens the app on Home's Apartment tab (App.tsx, HomePanel.tsx).
                        .setContentIntent(PendingIntent.getActivity(this, 1,
                            Intent(this, MainActivity::class.java).putExtra(MainActivity.OPEN, "apartment"),
                            PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT))
                        .setAutoCancel(true)
                        .build())
                    last = maxOf(last, id)
                }
                p.edit().putLong("apartment_seen", maxOf(last, latest)).apply()
            }
        } catch (e: Exception) {
            // Asked again when the counter next comes back.
            Log.i(TAG, "apartment: ${e.javaClass.simpleName}: ${e.message}")
        }
    }

    /** This month's events, and the next month's first day (an alarm a day
     *  ahead of an event on the 1st rings the month before); on failure (offline, signed out, no calendar for
     *  this user) the last ones stay. */
    private fun fetch() {
        val month = LocalDate.now().toString().substring(0, 7)
        try {
            Net.client.newCall(Request.Builder().url(Net.url("/api/calendar/events?month=$month&ahead_days=1")).build()).execute().use {
                check(it.isSuccessful) { "HTTP ${it.code}" }
                events = JSONObject(it.body!!.string()).getJSONArray("events")
            }
        } catch (e: Exception) {
            Log.i(TAG, "fetch $month: ${e.javaClass.simpleName}: ${e.message}")
        }
    }

    /** The titles of the alarms due now: per event, its latest occurrence at
     *  or before now that has an alarm, unless closed or snoozed. */
    private fun due(events: JSONArray, now: Long): List<String> {
        val latest = HashMap<Int, JSONObject>()
        for (i in 0 until events.length()) {
            val e = events.getJSONObject(i)
            if (!e.optBoolean("alarm") || dueAt(e) > now) continue
            val prev = latest[e.getInt("id")]
            if (prev == null || e.getString("start_date") > prev.getString("start_date")) latest[e.getInt("id")] = e
        }
        return latest.values.filter { e ->
            val date = e.getString("start_date")
            val acked = e.str("alarm_ack") == if (e.optBoolean("recurring")) date else "true"
            val snoozed = e.str("alarm_snooze_occurrence") == date && e.optLong("alarm_snooze_until", 0) > now
            !acked && !snoozed
        }.map { it.optString("title") }
    }

    /** All-day events are due from midnight, timed ones from their start,
     *  either way alarm_lead minutes earlier. */
    private fun dueAt(e: JSONObject): Long {
        val time = e.str("start_time")?.takeUnless { e.optBoolean("all_day") }?.let { LocalTime.parse(it) } ?: LocalTime.MIDNIGHT
        return LocalDateTime.of(LocalDate.parse(e.getString("start_date")), time)
            .atZone(ZoneId.systemDefault()).toInstant().toEpochMilli() - e.optLong("alarm_lead", 0) * 60_000
    }

    private fun JSONObject.str(key: String): String? = if (isNull(key)) null else optString(key)

    /** From WEATHER_AT, once a day (marked when shown, not when closed, so
     *  a restart cannot show it twice). Main thread. */
    private fun weather() {
        val p = prefs(this)
        val today = LocalDate.now().toString()
        if (!p.getBoolean("weather", true) || p.getString("weather_day", "") == today || LocalTime.now() < WEATHER_AT) return
        p.edit().putString("weather_day", today).apply()
        val window = Settings.canDrawOverlays(this) &&
            runCatching { startActivity(Intent(this, WeatherActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)) }.isSuccess
        if (!window) Bridge.emit("weather", JSONObject().put("show", true))
    }

    /** Ring for `due`, or stop when it is empty. Main thread. */
    private fun ring(due: List<String>) {
        if (due.isEmpty()) {
            if (!_ringing.value) return
            _ringing.value = false
            player?.release()
            player = null
            getSystemService(NotificationManager::class.java).cancel(NOTIF_ALARM)
            return
        }
        if (_ringing.value) return
        _ringing.value = true
        val open = Intent(this, AlarmActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        val pending = PendingIntent.getActivity(this, 1, open, PendingIntent.FLAG_IMMUTABLE or PendingIntent.FLAG_UPDATE_CURRENT)
        getSystemService(NotificationManager::class.java).notify(NOTIF_ALARM,
            NotificationCompat.Builder(this, CHANNEL_ALARM)
                .setSmallIcon(R.drawable.ic_launcher_foreground)
                .setContentTitle(due.first())
                .setContentText(if (due.size > 1) "+${due.size - 1}" else null)
                .setContentIntent(pending)
                .setFullScreenIntent(pending, true)
                .setCategory(NotificationCompat.CATEGORY_ALARM)
                .setPriority(NotificationCompat.PRIORITY_HIGH)
                .setOngoing(true)
                .build())
        if (Settings.canDrawOverlays(this)) runCatching { startActivity(open) }
        val uri = RingtoneManager.getActualDefaultRingtoneUri(this, RingtoneManager.TYPE_ALARM)
            ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
        player = runCatching {
            MediaPlayer().apply {
                setAudioAttributes(AudioAttributes.Builder()
                    .setUsage(AudioAttributes.USAGE_ALARM)
                    .setContentType(AudioAttributes.CONTENT_TYPE_MUSIC)
                    .build())
                setDataSource(this@AlarmService, uri)
                isLooping = true
                setOnPreparedListener { it.start() }
                prepareAsync()
            }
        }.getOrNull()
    }
}

/** Starts the alarm watcher (and live Earth sync) once the phone has
 *  booted, and after an update of the app (which stops them). */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action == Intent.ACTION_BOOT_COMPLETED || intent.action == Intent.ACTION_MY_PACKAGE_REPLACED) {
            AlarmService.start(context)
            // Live Earth sync's watcher; the 15-minute job comes back by itself.
            Sync.apply(context)
        }
    }
}
