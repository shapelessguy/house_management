package com.cyanhouse.shell

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.provider.DocumentsContract
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Log
import android.webkit.MimeTypeMap
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.OnBackPressedCallback
import androidx.core.content.IntentCompat
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.drop
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.lang.ref.WeakReference
import java.util.UUID

/** "Send to CyanHouse" in the phone's share sheet (My Files, Gallery, any
 *  app): one file (ACTION_SEND) or several (ACTION_SEND_MULTIPLE).
 *
 *  A see-through window over the app the files come from, like the alarm's
 *  (AlarmActivity), holding only the page's folder picker (/ui/?share=<id>,
 *  ShareWindow in ShareTarget.tsx): pictures and videos into Images or
 *  Documents, anything else into Documents. The app itself never comes up.
 *
 *  What comes in is `content://` links, readable only while this window is
 *  open, so the files are copied into the app's outbox (Outbox) while the
 *  picker loads. Once a folder is picked ("share.go") the window closes and
 *  Outbox uploads them in the background, with its notification. "Later"
 *  (or Back) closes it with the files kept: the app asks again when opened. */
class ShareActivity : ComponentActivity() {
    companion object {
        private val main = Handler(Looper.getMainLooper())
        private var current = WeakReference<ShareActivity>(null)

        /** Close the window, if it is up. Any thread. */
        fun close() = main.post { current.get()?.finish() }
    }

    private var web: WebView? = null
    private var failedUrl: String? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val uris = links(intent)
        if (uris.isEmpty()) {
            Toast.makeText(this, "Nothing to send", Toast.LENGTH_SHORT).show()
            finish(); return
        }
        current = WeakReference(this)
        val id = "${System.currentTimeMillis()}-${UUID.randomUUID().toString().take(8)}"
        show(id, uris.size)
        lifecycleScope.launch {
            val ok = withContext(Dispatchers.IO) {
                runCatching { Outbox.receive(applicationContext, uris.mapNotNull { incoming(it) }, id) }
                    .onFailure { Log.w("Share", "could not take the files", it) }.getOrNull() != null
            }
            if (!ok) {
                Toast.makeText(this@ShareActivity, "Could not read those files", Toast.LENGTH_LONG).show()
                finish()
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun show(id: String, count: Int) {
        Net.init()
        val w = WebView(this).apply {
            setBackgroundColor(Color.TRANSPARENT)
            settings.javaScriptEnabled = true
            settings.domStorageEnabled = true
            webViewClient = object : WebViewClient() {
                override fun shouldInterceptRequest(view: WebView, request: WebResourceRequest): WebResourceResponse? =
                    WebSetup.assets(this@ShareActivity).intercept(request)

                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest) = true

                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (!request.isForMainFrame) return
                    Log.i("Share", "page load failed (${error.errorCode} ${error.description})")
                    failedUrl = request.url.toString()
                    Route.recheck(this@ShareActivity)
                }
            }
        }
        web = w
        Bridge.attach(w, this)
        setContentView(w)

        // Back: the page's "Later" (its own back handling first, e.g. a new folder's name).
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                w.evaluateJavascript("window.cyanBack ? window.cyanBack() : false") { handled ->
                    if (handled != "true") finish()
                }
            }
        })

        Route.start(this)
        lifecycleScope.launch {
            Route.decisions.drop(1).collect {
                val url = failedUrl ?: return@collect
                failedUrl = null
                w.loadUrl(url)
            }
        }
        WebSetup.proxyThen(this) {
            lifecycleScope.launch {
                Route.decisions.first { it > 0 }
                w.loadUrl("https://${Route.PUBLIC_HOST}/ui/?share=$id&n=$count")
            }
        }
    }

    override fun onDestroy() {
        if (current.get() === this) current = WeakReference(null)
        web?.destroy()
        super.onDestroy()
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
