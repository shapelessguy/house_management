package com.cyanhouse.shell

import android.annotation.SuppressLint
import android.content.Intent
import android.graphics.Color
import android.net.Uri
import android.os.Bundle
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
 *  Outbox uploads them in the background, with its notification. Cancel
 *  (or Back, or a tap beside the sheet) closes it and drops the files. */
class ShareActivity : ComponentActivity() {
    private var web: WebView? = null
    private var failedUrl: String? = null
    private var id = ""
    /** The route was asked again once since the last page that loaded: a
     *  load failing again waits for the network to change (Route's callback). */
    private var askedAgain = false

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val uris = links(intent)
        if (uris.isEmpty()) {
            Toast.makeText(this, "Nothing to send", Toast.LENGTH_SHORT).show()
            finish(); return
        }
        id = "${System.currentTimeMillis()}-${UUID.randomUUID().toString().take(8)}"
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

                // The offline sheet's two links; anything else stays put.
                override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                    when (request.url.toString()) {
                        RETRY -> failedUrl?.let { failedUrl = null; askedAgain = false; view.loadUrl(it) }
                        CANCEL -> finish()
                    }
                    return true
                }

                override fun onPageFinished(view: WebView, url: String?) {
                    if (url?.startsWith("https://") == true && failedUrl == null) askedAgain = false
                }

                override fun onReceivedError(view: WebView, request: WebResourceRequest, error: WebResourceError) {
                    if (!request.isForMainFrame) return
                    Log.i("Share", "page load failed (${error.errorCode} ${error.description})")
                    unreachable(view, request.url.toString())
                }

                // The server answering with an error of its own (down, restarting).
                override fun onReceivedHttpError(view: WebView, request: WebResourceRequest, response: WebResourceResponse) {
                    if (!request.isForMainFrame || response.statusCode < 500) return
                    Log.i("Share", "page load failed (HTTP ${response.statusCode})")
                    unreachable(view, request.url.toString())
                }
            }
        }
        web = w
        Bridge.attach(w, this)
        setContentView(w)

        // Back: the page's Cancel (its own back handling first, e.g. a new folder's name).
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

    /** The page did not load: instead of the WebView's own error page, a
     *  sheet like the picker's saying so, with Try again and Cancel. It is
     *  tried again by itself once the network changes (Route's decisions). */
    private fun unreachable(view: WebView, url: String) {
        if (url.startsWith("https://")) failedUrl = url
        view.stopLoading()
        view.loadDataWithBaseURL(null, offlineHtml(), "text/html", "utf-8", null)
        if (!askedAgain) { askedAgain = true; Route.recheck(this) }
    }

    private fun offlineHtml(): String {
        val (title, body, retry, cancel) = when (java.util.Locale.getDefault().language) {
            "it" -> listOf("Nessuna connessione", "CyanHouse non è raggiungibile, quindi le cartelle non si possono mostrare. Riprova da solo appena torni online.", "Riprova", "Annulla")
            "de" -> listOf("Keine Verbindung", "CyanHouse ist nicht erreichbar, daher können die Ordner nicht angezeigt werden. Sobald du wieder online bist, wird es automatisch erneut versucht.", "Erneut versuchen", "Abbrechen")
            else -> listOf("No connection", "CyanHouse can't be reached, so your folders can't be shown. It tries again by itself as soon as you're back online.", "Try again", "Cancel")
        }
        return """<!DOCTYPE html><html><head><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<style>
html,body{margin:0;height:100%;background:transparent;font-family:system-ui,sans-serif;color:#e6e6e6}
a.shade{position:fixed;inset:0;background:rgba(0,0,0,.45)}
.sheet{position:fixed;left:0;right:0;bottom:0;background:#161a23;border-radius:18px 18px 0 0;padding:10px 20px max(64px, calc(16px + env(safe-area-inset-bottom)));box-shadow:0 -8px 30px rgba(0,0,0,.5)}
.grip{width:44px;height:5px;border-radius:3px;background:#2a2f3a;margin:0 auto 18px}
.icon{width:44px;height:44px;border-radius:50%;background:#1c2029;display:grid;place-items:center;margin-bottom:12px}
h1{font-size:1.25rem;margin:0 0 6px}
p{margin:0 0 22px;color:#8b93a1;line-height:1.4}
a.btn{display:block;text-align:center;text-decoration:none;border-radius:12px;padding:14px;font-weight:600;font-size:1rem}
a.go{background:#ff5a5a;color:#fff;margin-bottom:6px}
a.no{color:#ff5a5a}
</style></head><body>
<a class="shade" href="$CANCEL" aria-label="$cancel"></a>
<div class="sheet"><div class="grip"></div>
<div class="icon"><svg viewBox="0 0 24 24" width="22" height="22" fill="none" stroke="#8b93a1" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M2 8.8a15 15 0 0 1 4.2-2.6M10 5.1A15 15 0 0 1 22 8.8M5 12.9a10 10 0 0 1 5.2-2.7M15.5 10.6a10 10 0 0 1 3.5 2.3M8.5 16.4a5 5 0 0 1 7 0M12 20h.01M3 3l18 18"/></svg></div>
<h1>$title</h1><p>$body</p>
<a class="btn go" href="$RETRY">$retry</a>
<a class="btn no" href="$CANCEL">$cancel</a>
</div></body></html>"""
    }

    override fun onDestroy() {
        // Closed without Upload (Cancel, Back, a tap beside the sheet, or
        // swiped away): the files go, as if never shared.
        if (isFinishing) Outbox.drop(this, id)
        web?.destroy()
        super.onDestroy()
    }

    private companion object {
        const val RETRY = "cyan://retry"
        const val CANCEL = "cyan://cancel"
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
