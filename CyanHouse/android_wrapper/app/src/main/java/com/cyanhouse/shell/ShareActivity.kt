package com.cyanhouse.shell

import android.content.Intent
import android.net.Uri
import android.os.Bundle
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Log
import android.webkit.MimeTypeMap
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.core.content.IntentCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** "Send to CyanHouse" in the phone's share sheet (My Files, Gallery, any
 *  app): one file (ACTION_SEND) or several (ACTION_SEND_MULTIPLE).
 *
 *  What comes in is `content://` links, readable only while this window is
 *  open. So the files are copied into the app's outbox first (Outbox), and
 *  only then is the app brought up, where the page asks where they go
 *  (ShareTarget.tsx): pictures and videos into Images or Documents,
 *  anything else into Documents. The upload itself is the outbox's, in the
 *  background. No window of its own: a toast while it copies. */
class ShareActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (savedInstanceState != null) return   // turned round mid-copy: the first one goes on
        val uris = links(intent)
        if (uris.isEmpty()) {
            Toast.makeText(this, "Nothing to send", Toast.LENGTH_SHORT).show()
            finish(); return
        }
        Toast.makeText(this, if (uris.size == 1) "Getting the file ready…" else "Getting ${uris.size} files ready…",
            Toast.LENGTH_SHORT).show()
        lifecycleScope.launch {
            val id = withContext(Dispatchers.IO) {
                runCatching { Outbox.receive(applicationContext, uris.mapNotNull { incoming(it) }) }
                    .onFailure { Log.w("Share", "could not take the files", it) }.getOrNull()
            }
            if (id == null) {
                Toast.makeText(this@ShareActivity, "Could not read those files", Toast.LENGTH_LONG).show()
            } else {
                // The page asks where they go as soon as it is up (ShareTarget).
                startActivity(Intent(this@ShareActivity, MainActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP))
            }
            finish()
        }
    }

    private fun links(i: Intent): List<Uri> = when (i.action) {
        Intent.ACTION_SEND -> listOfNotNull(IntentCompat.getParcelableExtra(i, Intent.EXTRA_STREAM, Uri::class.java))
        Intent.ACTION_SEND_MULTIPLE ->
            IntentCompat.getParcelableArrayListExtra(i, Intent.EXTRA_STREAM, Uri::class.java).orEmpty()
        else -> emptyList()
    }.distinct()

    /** One shared file, read whole into a file of the outbox's. */
    private fun incoming(uri: Uri): Outbox.Incoming? {
        val cr = contentResolver
        var name: String? = null
        var modified: Long? = null
        runCatching {
            cr.query(uri, null, null, null, null)?.use { c ->
                if (!c.moveToFirst()) return@use
                fun col(n: String) = c.getColumnIndex(n).takeIf { it >= 0 }
                col(OpenableColumns.DISPLAY_NAME)?.let { name = c.getString(it) }
                // A document's own date (ms), or a media file's (s).
                col(DocumentsContract.Document.COLUMN_LAST_MODIFIED)?.let { if (!c.isNull(it)) modified = c.getLong(it) }
                if (modified == null) col(MediaStore.MediaColumns.DATE_MODIFIED)?.let {
                    if (!c.isNull(it)) modified = c.getLong(it) * 1000
                }
            }
        }
        val mime = cr.getType(uri)
            ?: name?.substringAfterLast('.', "")?.lowercase()?.let { MimeTypeMap.getSingleton().getMimeTypeFromExtension(it) }
            ?: "application/octet-stream"
        val clean = (name ?: uri.lastPathSegment ?: "file").substringAfterLast('/').trim()
            .ifEmpty { "file" }.let { if (it.startsWith(".")) "_$it" else it }
        val temp = File.createTempFile("in-", ".part", Outbox.inbox(this))
        return runCatching {
            cr.openInputStream(uri)!!.use { input -> temp.outputStream().use { input.copyTo(it, 256 * 1024) } }
            modified?.let { if (it > 0) temp.setLastModified(it) }
            Outbox.Incoming(temp, clean, mime, modified ?: temp.lastModified())
        }.getOrElse {
            Log.w("Share", "could not read $uri", it)
            temp.delete(); null
        }
    }
}
