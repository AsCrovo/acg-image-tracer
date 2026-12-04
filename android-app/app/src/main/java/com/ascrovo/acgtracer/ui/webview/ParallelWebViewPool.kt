package com.ascrovo.acgtracer.ui.webview

import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.util.Base64
import android.view.View
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.JavascriptInterface
import android.webkit.ValueCallback
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import android.widget.FrameLayout
import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.UploadStrategy
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.WebExtractedCandidate
import com.ascrovo.acgtracer.util.WebResultExtractor
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.io.File

enum class SiteLoadStatus {
    IDLE,
    LOADING,
    SEARCHING,
    DONE,
    NEED_ACTION,
    ERROR,
}

data class SiteTabRuntimeState(
    val siteId: String,
    val status: SiteLoadStatus = SiteLoadStatus.IDLE,
    val progress: Int = 0,
    val message: String = "",
    val currentUrl: String = "",
    val canGoBack: Boolean = false,
)

/**
 * Keeps one active WebView per enabled search site inside a single FrameLayout,
 * toggling visibility instead of detaching/recreating so all sites upload and render
 * concurrently in the background.
 */
class ParallelWebViewPool(
    private val context: Context,
    private val onRequestManualFilePick: ((ValueCallback<Array<Uri>>) -> Unit)? = null,
) {

    val container: FrameLayout = FrameLayout(context).apply {
        layoutParams = ViewGroup.LayoutParams(
            ViewGroup.LayoutParams.MATCH_PARENT,
            ViewGroup.LayoutParams.MATCH_PARENT,
        )
    }

    private class SiteSlot(
        var config: SearchSiteConfig,
        val webView: WebView,
        @Volatile var uploadDispatchedForToken: String = "",
        @Volatile var searchStartedForToken: String = "",
        @Volatile var clearHistoryOnResultFinish: Boolean = false,
    )

    private val slots = linkedMapOf<String, SiteSlot>()
    private var currentImage: PreparedSearchImage? = null
    private var currentImageBase64: String = ""
    private var currentSearchToken: String = ""
    private var activeSiteId: String = ""

    @Volatile
    var manualPickNextChooser: Boolean = false

    @Volatile
    var onTryOpenNativeApp: ((String) -> Boolean)? = null

    private val _tabStates = MutableStateFlow<Map<String, SiteTabRuntimeState>>(emptyMap())
    val tabStates: StateFlow<Map<String, SiteTabRuntimeState>> = _tabStates.asStateFlow()

    private val _extractedResults = MutableSharedFlow<Pair<PreparedSearchImage, WebExtractedCandidate>>(
        extraBufferCapacity = 32,
    )
    val extractedResults: SharedFlow<Pair<PreparedSearchImage, WebExtractedCandidate>> =
        _extractedResults.asSharedFlow()

    fun syncSites(sites: List<SearchSiteConfig>, activeId: String) {
        val enabledSites = sites.filter { it.enabled }.sortedBy { it.order }
        val enabledIds = enabledSites.mapTo(mutableSetOf()) { it.id }

        // Remove disabled sites
        val toRemove = slots.keys.filter { it !in enabledIds }
        for (id in toRemove) {
            slots.remove(id)?.let { slot ->
                container.removeView(slot.webView)
                slot.webView.stopLoading()
                slot.webView.destroy()
            }
            _tabStates.update { it - id }
        }

        // Create or update enabled sites
        for (site in enabledSites) {
            val existing = slots[site.id]
            if (existing == null) {
                val wv = createConfiguredWebView(site)
                val slot = SiteSlot(config = site, webView = wv)
                slots[site.id] = slot
                container.addView(
                    wv,
                    FrameLayout.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    ),
                )
                _tabStates.update {
                    it + (site.id to SiteTabRuntimeState(siteId = site.id, currentUrl = site.url))
                }
                if (currentImage != null && slot.searchStartedForToken != currentSearchToken) {
                    launchSearchOnSlot(slot)
                }
            } else {
                existing.config = site
            }
        }

        setActiveSite(activeId)
    }

    fun setActiveSite(siteId: String) {
        activeSiteId = siteId
        for ((id, slot) in slots) {
            slot.webView.visibility = if (id == siteId) View.VISIBLE else View.INVISIBLE
        }
        val activeSlot = slots[siteId]
        if (activeSlot != null &&
            currentImage != null &&
            currentSearchToken.isNotEmpty() &&
            activeSlot.searchStartedForToken != currentSearchToken
        ) {
            launchSearchOnSlot(activeSlot)
        }
    }

    fun startParallelSearch(image: PreparedSearchImage) {
        val newToken = "${image.id}_${image.webSearchFile.lastModified()}_${image.webSearchFile.length()}"
        if (newToken == currentSearchToken) {
            return
        }
        currentImage = image
        currentImageBase64 = encodeFileBase64(image.webSearchFile)
        currentSearchToken = newToken

        for (slot in slots.values) {
            slot.uploadDispatchedForToken = ""
            slot.searchStartedForToken = ""
            launchSearchOnSlot(slot)
        }
    }

    fun reloadSite(siteId: String) {
        val slot = slots[siteId] ?: return
        slot.uploadDispatchedForToken = ""
        slot.searchStartedForToken = ""
        launchSearchOnSlot(slot, forceImmediate = true)
    }

    fun openUrlInActiveOrSite(siteId: String, url: String) {
        val slot = slots[siteId] ?: slots.values.firstOrNull() ?: return
        slot.uploadDispatchedForToken = currentSearchToken
        slot.webView.loadUrl(url)
    }

    fun goBack(siteId: String): Boolean {
        val wv = slots[siteId]?.webView ?: return false
        if (wv.canGoBack()) {
            wv.goBack()
            updateState(siteId) { it.copy(canGoBack = wv.canGoBack()) }
            return true
        }
        return false
    }

    fun clearActiveSearch() {
        currentImage = null
        currentImageBase64 = ""
        currentSearchToken = ""
        for (slot in slots.values) {
            slot.uploadDispatchedForToken = ""
            slot.searchStartedForToken = ""
            slot.clearHistoryOnResultFinish = false
            slot.webView.stopLoading()
            slot.webView.loadUrl("about:blank")
        }
        _tabStates.update { map ->
            map.mapValues { (_, st) ->
                st.copy(status = SiteLoadStatus.IDLE, progress = 0, canGoBack = false, message = "")
            }
        }
    }

    fun triggerNextFileChooserManually(siteId: String) {
        val wv = slots[siteId]?.webView ?: return
        manualPickNextChooser = true
        wv.evaluateJavascript(
            "(function(){var i=document.querySelector(\"input[type='file']\"); if(i) i.click();})();",
            null,
        )
    }

    fun destroyAll() {
        for (slot in slots.values) {
            container.removeView(slot.webView)
            slot.webView.stopLoading()
            slot.webView.destroy()
        }
        slots.clear()
        _tabStates.value = emptyMap()
    }

    private fun launchSearchOnSlot(slot: SiteSlot, forceImmediate: Boolean = false) {
        val site = slot.config
        if (!forceImmediate && site.lazyOnSelect && site.id != activeSiteId) {
            updateState(site.id) {
                it.copy(status = SiteLoadStatus.IDLE, progress = 0, message = "待切到此页时再搜(节省限额)")
            }
            return
        }
        slot.searchStartedForToken = currentSearchToken
        slot.clearHistoryOnResultFinish = true
        if (site.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST &&
            site.postActionUrl.isNotBlank() &&
            currentImage != null
        ) {
            launchDirectMultipartUpload(slot)
            return
        }
        updateState(site.id) {
            it.copy(status = SiteLoadStatus.LOADING, progress = 5, message = "正在连接 ${site.name}...")
        }
        slot.webView.stopLoading()
        slot.webView.loadUrl(site.url)
    }

    private fun launchDirectMultipartUpload(slot: SiteSlot) {
        val site = slot.config
        val img = currentImage ?: return
        slot.searchStartedForToken = currentSearchToken
        slot.uploadDispatchedForToken = currentSearchToken
        slot.clearHistoryOnResultFinish = true
        updateState(site.id) {
            it.copy(status = SiteLoadStatus.SEARCHING, progress = 15, message = "正在向 ${site.name} 直传图片...")
        }
        val html = WebViewUploadScripts.buildDirectMultipartBootstrapHtml(site, img.displayName)
        slot.webView.stopLoading()
        slot.webView.loadDataWithBaseURL(site.url, html, "text/html", "UTF-8", null)
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun createConfiguredWebView(site: SearchSiteConfig): WebView {
        val wv = WebView(context)
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(wv, true)
        }
        wv.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            allowFileAccess = true
            allowContentAccess = true
            useWideViewPort = true
            loadWithOverviewMode = true
            builtInZoomControls = true
            displayZoomControls = false
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            userAgentString =
                "Mozilla/5.0 (Linux; Android 10; K) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36"
        }

        wv.addJavascriptInterface(TracerJsBridge(site.id), "AcgTracerBridge")

        wv.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val url = request?.url?.toString() ?: return false
                if (url.startsWith("http://") || url.startsWith("https://")) {
                    if (request.isForMainFrame && request.hasGesture() &&
                        ExternalAppLauncher.shouldPreferNativeAppFromWebView(url)
                    ) {
                        val navLink = WebResultExtractor.parseSourceLink(url)
                        val img = currentImage
                        if (img != null && navLink != null && navLink.isArtworkPage) {
                            _extractedResults.tryEmit(
                                img to WebExtractedCandidate(
                                    siteId = site.id,
                                    siteName = site.name,
                                    sourceUrl = navLink.canonicalUrl,
                                    platform = navLink.platform,
                                    pid = navLink.pid,
                                    artist = navLink.artistHint,
                                    authorId = navLink.authorIdHint,
                                    title = "",
                                    confirmedByNavigation = true,
                                ),
                            )
                        }
                        if (onTryOpenNativeApp?.invoke(url) == true) {
                            return true
                        }
                    }
                    return false
                }
                val slot = slots[site.id]
                if ((url.startsWith("intent://") || url.startsWith("googleapp://")) &&
                    slot != null &&
                    slot.config.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST &&
                    currentImage != null
                ) {
                    launchDirectMultipartUpload(slot)
                    return true
                }
                runCatching {
                    context.startActivity(
                        Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        },
                    )
                }
                return true
            }

            override fun onPageStarted(view: WebView?, url: String?, favicon: Bitmap?) {
                val slot = slots[site.id] ?: return
                updateState(site.id) {
                    it.copy(
                        currentUrl = url.orEmpty(),
                        canGoBack = view?.canGoBack() == true,
                        status = if (slot.uploadDispatchedForToken == currentSearchToken) {
                            SiteLoadStatus.SEARCHING
                        } else {
                            SiteLoadStatus.LOADING
                        },
                    )
                }
            }

            override fun onPageFinished(view: WebView?, url: String?) {
                runCatching { CookieManager.getInstance().flush() }
                val slot = slots[site.id] ?: return
                val currentUrl = url.orEmpty()
                val img = currentImage
                if (img == null) {
                    updateState(site.id) {
                        it.copy(
                            status = SiteLoadStatus.DONE,
                            progress = 100,
                            currentUrl = currentUrl,
                            canGoBack = view?.canGoBack() == true,
                        )
                    }
                    return
                }

                if (slot.config.id == "google_lens" &&
                    (currentUrl.contains("google.com") || currentUrl.contains("lens.google.com"))
                ) {
                    view?.evaluateJavascript(WebViewUploadScripts.buildGoogleCameraInterceptScript(), null)
                }

                if (slot.uploadDispatchedForToken != currentSearchToken) {
                    // Lock synchronously on main thread so repeated onPageFinished events cannot double-submit.
                    slot.uploadDispatchedForToken = currentSearchToken
                    val tokenJs = "window.__acgTracerCurrentToken = '${currentSearchToken}';"
                    val injectJs = WebViewUploadScripts.buildAutoInjectScript(slot.config, img.displayName)
                    view?.evaluateJavascript(tokenJs + injectJs, null)
                } else {
                    val isBootstrapPage = slot.config.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST &&
                        currentUrl.trimEnd('/') == slot.config.url.trimEnd('/')
                    if (!isBootstrapPage && slot.clearHistoryOnResultFinish) {
                        view?.clearHistory()
                        slot.clearHistoryOnResultFinish = false
                    }
                    updateState(site.id) {
                        it.copy(
                            status = if (isBootstrapPage) SiteLoadStatus.SEARCHING else SiteLoadStatus.DONE,
                            progress = if (isBootstrapPage) 30 else 100,
                            message = if (isBootstrapPage) "正在等待 ${slot.config.name} 返回结果..." else "搜索结果已就绪",
                            currentUrl = currentUrl,
                            canGoBack = view?.canGoBack() == true,
                        )
                    }
                    if (!isBootstrapPage && slot.config.id == "saucenao") {
                        val tokenSnapshot = currentSearchToken
                        view?.evaluateJavascript(
                            "(function(){var t=document.body?document.body.innerText:'';var m=t.match(/Daily Search Limit Exceeded|Search Rate Too High/i);return m?m[0]:'';})();",
                        ) { raw ->
                            val hit = raw?.trim('"', ' ')?.takeIf { it.isNotBlank() && it != "null" }
                            if (hit != null) {
                                val isDaily = hit.contains("Daily", ignoreCase = true)
                                updateState(site.id) { st ->
                                    st.copy(
                                        status = SiteLoadStatus.ERROR,
                                        progress = 100,
                                        message = if (isDaily) {
                                            "SauceNAO 今日额度已用尽，请切换其他标签页（Ascii2d/Google/Yandex）或点「AI 溯源」"
                                        } else {
                                            "SauceNAO 触发 30 秒频次限制，请稍后刷新或切换其他标签页"
                                        },
                                    )
                                }
                            } else {
                                scheduleResultExtraction(slot, tokenSnapshot, delayMs = 150L)
                            }
                        }
                    } else if (!isBootstrapPage) {
                        val navLink = WebResultExtractor.parseSourceLink(currentUrl)
                        if (navLink != null && navLink.isArtworkPage) {
                            _extractedResults.tryEmit(
                                img to WebExtractedCandidate(
                                    siteId = slot.config.id,
                                    siteName = slot.config.name,
                                    sourceUrl = navLink.canonicalUrl,
                                    platform = navLink.platform,
                                    pid = navLink.pid,
                                    artist = navLink.artistHint,
                                    authorId = navLink.authorIdHint,
                                    title = WebResultExtractor.cleanPageTitle(view?.title.orEmpty()),
                                    confirmedByNavigation = true,
                                ),
                            )
                        } else {
                            scheduleResultExtraction(slot, currentSearchToken, delayMs = 250L)
                        }
                    }
                }
            }

            override fun onReceivedError(
                view: WebView?,
                request: WebResourceRequest?,
                error: WebResourceError?,
            ) {
                if (request?.isForMainFrame == true) {
                    updateState(site.id) {
                        it.copy(
                            status = SiteLoadStatus.ERROR,
                            progress = 0,
                            message = "连接失败(${error?.description ?: "网络超时"})，如未开梯子可开启中转或检查代理",
                            canGoBack = view?.canGoBack() == true,
                        )
                    }
                }
            }
        }

        wv.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView?, newProgress: Int) {
                updateState(site.id) { st ->
                    val nextStatus = if (newProgress >= 100 && st.status == SiteLoadStatus.SEARCHING) {
                        SiteLoadStatus.DONE
                    } else {
                        st.status
                    }
                    st.copy(progress = newProgress, status = nextStatus)
                }
            }

            override fun onShowFileChooser(
                webView: WebView?,
                filePathCallback: ValueCallback<Array<Uri>>?,
                fileChooserParams: FileChooserParams?,
            ): Boolean {
                if (filePathCallback == null) return false
                if (manualPickNextChooser && onRequestManualFilePick != null) {
                    manualPickNextChooser = false
                    onRequestManualFilePick.invoke(filePathCallback)
                    return true
                }
                val img = currentImage
                if (img != null) {
                    val slot = slots[site.id]
                    slot?.uploadDispatchedForToken = currentSearchToken
                    updateState(site.id) {
                        it.copy(status = SiteLoadStatus.SEARCHING, message = "已自动填入当前图片")
                    }
                    filePathCallback.onReceiveValue(arrayOf(img.webContentUri))
                    if (slot != null) {
                        scheduleResultExtraction(slot, currentSearchToken, delayMs = 1500L)
                    }
                    return true
                }
                if (onRequestManualFilePick != null) {
                    onRequestManualFilePick.invoke(filePathCallback)
                    return true
                }
                return false
            }
        }

        return wv
    }

    private fun scheduleResultExtraction(slot: SiteSlot, token: String, delayMs: Long = 0L) {
        if (token.isEmpty()) return
        val action = Runnable {
            if (token == currentSearchToken && currentImage != null) {
                slot.webView.evaluateJavascript(
                    WebViewUploadScripts.buildResultExtractScript(slot.config.id, token),
                    null,
                )
            }
        }
        if (delayMs > 0L) {
            slot.webView.postDelayed(action, delayMs)
        } else {
            slot.webView.post(action)
        }
    }

    private fun updateState(siteId: String, transform: (SiteTabRuntimeState) -> SiteTabRuntimeState) {
        _tabStates.update { map ->
            val current = map[siteId] ?: SiteTabRuntimeState(siteId)
            map + (siteId to transform(current))
        }
    }

    private fun encodeFileBase64(file: File): String = runCatching {
        Base64.encodeToString(file.readBytes(), Base64.NO_WRAP)
    }.getOrDefault("")

    private inner class TracerJsBridge(private val siteId: String) {
        @JavascriptInterface
        fun getImageBase64(): String = currentImageBase64

        @JavascriptInterface
        fun getImageMime(): String = "image/jpeg"

        @JavascriptInterface
        fun getFileName(): String = currentImage?.displayName ?: "query.jpg"

        @JavascriptInterface
        fun triggerDirectUpload() {
            val slot = slots[siteId] ?: return
            slot.webView.post {
                if (slot.config.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST &&
                    slot.config.postActionUrl.isNotBlank() &&
                    currentImage != null
                ) {
                    launchDirectMultipartUpload(slot)
                }
            }
        }

        @JavascriptInterface
        fun onAutoUploadState(state: String, detail: String) {
            val slot = slots[siteId]
            val parsedStatus = when (state) {
                "SEARCHING" -> {
                    if (slot != null) slot.uploadDispatchedForToken = currentSearchToken
                    SiteLoadStatus.SEARCHING
                }
                "DONE" -> {
                    if (slot != null) slot.uploadDispatchedForToken = currentSearchToken
                    SiteLoadStatus.DONE
                }
                "NEED_ACTION" -> {
                    // Allow retry if a Cloudflare/interstitial page had no file input yet.
                    if (slot != null && detail.contains("请点页面上传图标")) {
                        slot.uploadDispatchedForToken = ""
                    }
                    SiteLoadStatus.NEED_ACTION
                }
                "ERROR" -> SiteLoadStatus.ERROR
                else -> SiteLoadStatus.LOADING
            }
            updateState(siteId) {
                it.copy(status = parsedStatus, message = detail)
            }
            if (slot != null &&
                (parsedStatus == SiteLoadStatus.SEARCHING || parsedStatus == SiteLoadStatus.DONE) &&
                slot.config.uploadStrategy != UploadStrategy.DIRECT_MULTIPART_POST
            ) {
                val tokenSnapshot = currentSearchToken
                slot.webView.post {
                    scheduleResultExtraction(slot, tokenSnapshot, delayMs = 1200L)
                }
            }
        }

        @JavascriptInterface
        fun onExtractedResults(searchToken: String, payloadJson: String) {
            if (searchToken != currentSearchToken) return
            val img = currentImage ?: return
            val site = slots[siteId]?.config ?: return
            val candidate = WebResultExtractor.parseExtractedPayload(site.id, site.name, payloadJson)
                ?: return
            _extractedResults.tryEmit(img to candidate)
        }
    }
}
