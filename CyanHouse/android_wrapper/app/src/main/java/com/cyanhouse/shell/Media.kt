package com.cyanhouse.shell

import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.media.MediaScannerConnection
import android.os.Environment
import android.provider.MediaStore
import androidx.core.content.FileProvider
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.io.InputStream
import java.io.OutputStream
import java.util.concurrent.Executors

/** The picture viewer's Download and Share (react_ui panels/mediaActions.ts).
 *
 *  "media.save": the file into /storage/emulated/0/CyanhouseImages (with the
 *  all-files access Earth sync has; without it, Download/CyanhouseImages),
 *  where the phone's gallery finds it.
 *  "media.share": the file into the cache, then Android's own share panel.
 *
 *  Both fetch through [Net] (the LAN way when there is one, with the page's
 *  login) and tell the page how far they are: [Bridge.emit] "media"
 *  {id, op, got, total, state: running | done | error}. */
object Media {
    const val FOLDER = "CyanhouseImages"
    private val pool = Executors.newSingleThreadExecutor()

    fun save(ctx: Context, m: JSONObject) = run(ctx, m, "save")
    fun share(ctx: Context, m: JSONObject) = run(ctx, m, "share")

    private fun run(ctx: Context, m: JSONObject, op: String) {
        val id = m.optString("id")
        val url = m.optString("url")
        val name = safeName(m.optString("name").ifBlank { "file" })
        pool.execute {
            try {
                if (op == "save") saveFile(ctx, id, url, name) else shareFile(ctx, id, url, name)
                state(id, op, 0, 0, "done")
            } catch (e: Exception) {
                state(id, op, 0, 0, "error", e.message ?: e.javaClass.simpleName)
            }
        }
    }

    private fun state(id: String, op: String, got: Long, total: Long, s: String, error: String? = null) =
        Bridge.emit("media", JSONObject().put("id", id).put("op", op).put("got", got).put("total", total)
            .put("state", s).apply { if (error != null) put("error", error) })

    /** The download, copied into `out`, with progress at most ~6 times a second. */
    private fun fetch(id: String, op: String, url: String, out: () -> OutputStream): String? {
        Net.client.newCall(Request.Builder().url(Net.url(url)).build()).execute().use { r ->
            if (!r.isSuccessful) throw IllegalStateException("HTTP ${r.code}")
            val body = r.body ?: throw IllegalStateException("empty answer")
            val total = body.contentLength()
            state(id, op, 0, total, "running")
            out().use { o -> copy(body.byteStream(), o) { got -> state(id, op, got, total, "running") } }
            return body.contentType()?.let { "${it.type}/${it.subtype}" }
        }
    }

    private fun copy(i: InputStream, o: OutputStream, progress: (Long) -> Unit) {
        val buf = ByteArray(64 * 1024)
        var got = 0L
        var last = 0L
        while (true) {
            val n = i.read(buf)
            if (n < 0) break
            o.write(buf, 0, n)
            got += n
            val now = System.currentTimeMillis()
            if (now - last > 150) { last = now; progress(got) }
        }
    }

    private fun saveFile(ctx: Context, id: String, url: String, name: String) {
        if (Environment.isExternalStorageManager()) {
            val dir = File(Environment.getExternalStorageDirectory(), FOLDER).apply { mkdirs() }
            val target = free(dir, name)
            val part = File(dir, ".${target.name}.part")
            try {
                fetch(id, "save", url) { part.outputStream() }
                if (!part.renameTo(target)) throw IllegalStateException("could not write ${target.name}")
            } finally {
                part.delete()
            }
            MediaScannerConnection.scanFile(ctx, arrayOf(target.path), null, null)
            return
        }
        // No all-files access: Download/CyanhouseImages, through MediaStore.
        val res = ctx.contentResolver
        val uri = res.insert(MediaStore.Downloads.EXTERNAL_CONTENT_URI, ContentValues().apply {
            put(MediaStore.MediaColumns.DISPLAY_NAME, name)
            put(MediaStore.MediaColumns.RELATIVE_PATH, "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER")
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }) ?: throw IllegalStateException("could not write $name")
        try {
            fetch(id, "save", url) { res.openOutputStream(uri) ?: throw IllegalStateException("could not write $name") }
            res.update(uri, ContentValues().apply { put(MediaStore.MediaColumns.IS_PENDING, 0) }, null, null)
        } catch (e: Exception) {
            res.delete(uri, null, null)
            throw e
        }
    }

    private fun shareFile(ctx: Context, id: String, url: String, name: String) {
        // One share at a time: the last one's file goes when the next starts.
        val dir = File(ctx.cacheDir, "share").apply { deleteRecursively(); mkdirs() }
        val file = File(dir, name)
        val type = fetch(id, "share", url) { file.outputStream() } ?: "application/octet-stream"
        val uri = FileProvider.getUriForFile(ctx, "${ctx.packageName}.files", file)
        val send = Intent(Intent.ACTION_SEND)
            .setType(type)
            .putExtra(Intent.EXTRA_STREAM, uri)
            .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
        ctx.startActivity(Intent.createChooser(send, null).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    /** `name` in `dir`, or "name (1).ext", "name (2).ext"... if it is taken. */
    private fun free(dir: File, name: String): File {
        var f = File(dir, name)
        val dot = name.lastIndexOf('.').takeIf { it > 0 } ?: name.length
        var n = 1
        while (f.exists()) f = File(dir, "${name.substring(0, dot)} (${n++})${name.substring(dot)}")
        return f
    }

    private fun safeName(n: String) = n.substringAfterLast('/').replace(Regex("[\\\\:*?\"<>|\\x00-\\x1f]"), "_")
}
