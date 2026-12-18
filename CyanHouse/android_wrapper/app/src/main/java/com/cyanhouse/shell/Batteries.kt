package com.cyanhouse.shell

import android.Manifest
import android.bluetooth.BluetoothDevice
import android.bluetooth.BluetoothManager
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import android.util.Log
import androidx.core.content.ContextCompat
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import org.json.JSONObject

/** The charge of the Bluetooth devices connected to the phone, to CyanHouse
 *  (POST /api/batteries, api/routers/batteries.py), every [EVERY_MS] from
 *  AlarmService, like CyanManagerScripts/bt_batteries does for the PCs.
 *
 *  Needs "Nearby devices" (BLUETOOTH_CONNECT), which the app never asks
 *  for: it stays off unless granted by hand (Settings, or
 *  `adb shell pm grant com.cyanhouse.shell android.permission.BLUETOOTH_CONNECT`).
 *  Without it, nothing happens at all.
 *
 *  Each paired device that is connected and reports a level is published
 *  as connected; one published on the last round and not now, once as
 *  disconnected with the last charge it had. Android has no public call for
 *  a Bluetooth device's battery: the hidden getBatteryLevel() and
 *  isConnected(), by reflection. */
object Batteries {
    private const val TAG = "Batteries"
    const val EVERY_MS = 60_000L
    private const val LAST = "batteries_last"

    fun allowed(context: Context): Boolean =
        Build.VERSION.SDK_INT >= Build.VERSION_CODES.S &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.BLUETOOTH_CONNECT) == PackageManager.PERMISSION_GRANTED

    private fun call(device: BluetoothDevice, method: String): Any? =
        try { BluetoothDevice::class.java.getMethod(method).invoke(device) } catch (e: Exception) { null }

    /** {name: percent} of the connected devices that report a level. */
    @Suppress("MissingPermission")
    private fun connected(context: Context): Map<String, Int> {
        val adapter = context.getSystemService(BluetoothManager::class.java)?.adapter ?: return emptyMap()
        if (!adapter.isEnabled) return emptyMap()
        val out = mutableMapOf<String, Int>()
        for (d in adapter.bondedDevices.orEmpty()) {
            if (call(d, "isConnected") != true) continue
            val level = call(d, "getBatteryLevel") as? Int ?: continue
            if (level !in 0..100) continue
            val name = d.alias?.takeIf { it.isNotBlank() } ?: d.name ?: d.address
            out[name] = level
        }
        return out
    }

    /** One round: read, publish, remember. */
    fun tick(context: Context) {
        if (!allowed(context)) return
        val prefs = context.getSharedPreferences("shell", Context.MODE_PRIVATE)
        val now = connected(context)
        val last = JSONObject(prefs.getString(LAST, "{}") ?: "{}")
        val send = now.map { (n, c) -> Triple(n, c, true) } +
            last.keys().asSequence().filter { it !in now }.map { Triple(it, last.getInt(it), false) }
        val json = "application/json".toMediaType()
        for ((name, charge, on) in send) {
            val body = JSONObject().put("name", name).put("charge", charge).put("connected", on).toString()
            Net.client.newCall(Request.Builder().url(Net.url("/api/batteries")).post(body.toRequestBody(json)).build())
                .execute().use { r -> check(r.isSuccessful) { "$name: HTTP ${r.code}" } }
        }
        prefs.edit().putString(LAST, JSONObject(now as Map<*, *>).toString()).apply()
        if (send.isNotEmpty()) Log.i(TAG, "published ${send.size}: ${send.joinToString { "${it.first} ${it.second}%" + if (it.third) "" else " (gone)" }}")
    }
}
