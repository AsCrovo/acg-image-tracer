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
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withContext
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
 * Pure deterministic rules for WebView upload tokens, navigation filtering, and sync gating.
 */
object WebSearchDispatchPolicy {

    private val TRAILING_SHORT_EXT_RE = Regex("""\.[A-Za-z0-9]{1,5}$""")
    private val UNSAFE_NAME_CHARS_RE = Regex("""[\r\n\t"]+""")

    fun buildBaseSearchToken(imageId: String, fileLastModified: Long, fileLength: Long): String =
        "${imageId}_${fileLastModified}_${fileLength}"

    fun buildSlotToken(baseToken: String, reloadSeq: Int): String =
        if (reloadSeq <= 0 || baseToken.isBlank()) baseToken else "${baseToken}_r${reloadSeq}"

    fun isIgnorablePageUrl(url: String?): Boolean {
        val u = url?.trim().orEmpty()
        return u.isEmpty() ||
            u.equals("about:blank", ignoreCase = true) ||
            u.startsWith("chrome-error://", ignoreCase = true) ||
            u.startsWith("data:text/html", ignoreCase = true)
    }

    fun shouldIgnorePageFinished(
        url: String?,
        awaitingNavigationStart: Boolean,
        isDirectMultipart: Boolean,
    ): Boolean {
        val u = url?.trim().orEmpty()
        if (u.isEmpty() ||
            u.equals("about:blank", ignoreCase = true) ||
            u.startsWith("chrome-error://", ignoreCase = true)
        ) {
            return true
        }
        return !isDirectMultipart && awaitingNavigationStart
    }

    /**
     * Normalizes display filename to match the actual JPEG bytes of webSearchFile
     * so engines never reject extension vs MIME mismatches (e.g. MD5 stems without extension).
     */
    fun sanitizeUploadFileName(displayName: String): String {
        val base = displayName
            .trim()
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .replace(UNSAFE_NAME_CHARS_RE, "")
            .trim()
        if (base.isEmpty()) return "query.jpg"
        val stem = TRAILING_SHORT_EXT_RE.replace(base, "").trim().ifEmpty { "query" }
        val bounded = if (stem.length > 96) stem.take(96) else stem
        return "$bounded.jpg"
    }

    fun shouldStartSlotsForSync(
        hasCurrentImage: Boolean,
        currentToken: String,
        slotStartedToken: String,
    ): Boolean = hasCurrentImage && currentToken.isNotEmpty() && slotStartedToken != currentToken
}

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
        @Volatile var activeSlotToken: String = "",
        @Volatile var reloadCounter: Int = 0,
        @Volatile var uploadConfirmedForToken: String = "",
        @Volatile var injectDispatchedUrl: String = "",
        @Volatile var searchStartedForToken: String = "",
        @Volatile var awaitingNavigationStart: Boolean = false,
        @Volatile var clearHistoryOnResultFinish: Boolean = false,
    )

    private val slots = linkedMapOf<String, SiteSlot>()
    @Volatile
    private var currentImage: PreparedSearchImage? = null
    @Volatile
    private var currentImageBase64: String = ""
    @Volatile
    private var currentSearchToken: String = ""
    private var latestSearchRequestSeq: Long = 0L
    private var activeSiteId: String = ""

    @Volatile
    var isDarkTheme: Boolean = false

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
        // Bind activeSiteId BEFORE launching slots so lazyOnSelect evaluates against the real active tab.
        activeSiteId = activeId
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

        val hasImg = currentImage != null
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
                if (WebSearchDispatchPolicy.shouldStartSlotsForSync(hasImg, currentSearchToken, slot.searchStartedForToken)) {
                    slot.activeSlotToken = currentSearchToken
                    launchSearchOnSlot(slot)
                }
            } else {
                existing.config = site
                if (WebSearchDispatchPolicy.shouldStartSlotsForSync(hasImg, currentSearchToken, existing.searchStartedForToken)) {
                    if (existing.activeSlotToken.isEmpty()) {
                        existing.activeSlotToken = currentSearchToken
                    }
                    launchSearchOnSlot(existing)
                }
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
            WebSearchDispatchPolicy.shouldStartSlotsForSync(
                currentImage != null,
                currentSearchToken,
                activeSlot.searchStartedForToken,
            )
        ) {
            if (activeSlot.activeSlotToken.isEmpty()) {
                activeSlot.activeSlotToken = currentSearchToken
            }
            launchSearchOnSlot(activeSlot)
        }
    }

    suspend fun startParallelSearch(image: PreparedSearchImage) {
        val newToken = WebSearchDispatchPolicy.buildBaseSearchToken(
            imageId = image.id,
            fileLastModified = image.webSearchFile.lastModified(),
            fileLength = image.webSearchFile.length(),
        )
        if (newToken == currentSearchToken && currentImage != null && currentImageBase64.isNotEmpty()) {
            for (slot in slots.values) {
                if (WebSearchDispatchPolicy.shouldStartSlotsForSync(true, currentSearchToken, slot.searchStartedForToken)) {
                    if (slot.activeSlotToken.isEmpty()) {
                        slot.activeSlotToken = currentSearchToken
                    }
                    launchSearchOnSlot(slot)
                }
            }
            return
        }

        val reqSeq = ++latestSearchRequestSeq
        val encoded = withContext(Dispatchers.IO) { encodeFileBase64(image.webSearchFile) }
        if (reqSeq != latestSearchRequestSeq) {
            return
        }

        currentImage = image
        currentImageBase64 = encoded
        currentSearchToken = newToken

        for (slot in slots.values) {
            slot.reloadCounter = 0
            slot.activeSlotToken = newToken
            slot.uploadConfirmedForToken = ""
            slot.injectDispatchedUrl = ""
            slot.searchStartedForToken = ""
            launchSearchOnSlot(slot)
        }
    }

    suspend fun reloadSite(siteId: String, fallbackImage: PreparedSearchImage? = null) {
        val img = currentImage ?: fallbackImage ?: return
        val expectedToken = WebSearchDispatchPolicy.buildBaseSearchToken(
            imageId = img.id,
            fileLastModified = img.webSearchFile.lastModified(),
            fileLength = img.webSearchFile.length(),
        )
        val wasRebound = currentImage == null || currentSearchToken != expectedToken || currentImageBase64.isEmpty()
        if (wasRebound) {
            val reqSeq = ++latestSearchRequestSeq
            val encoded = withContext(Dispatchers.IO) { encodeFileBase64(img.webSearchFile) }
            if (reqSeq != latestSearchRequestSeq) {
                return
            }
            currentImage = img
            currentImageBase64 = encoded
            currentSearchToken = expectedToken
        }

        val slot = slots[siteId]
        if (slot != null) {
            slot.reloadCounter += 1
            slot.activeSlotToken = WebSearchDispatchPolicy.buildSlotToken(currentSearchToken, slot.reloadCounter)
            slot.uploadConfirmedForToken = ""
            slot.injectDispatchedUrl = ""
            slot.searchStartedForToken = ""
            launchSearchOnSlot(slot, forceImmediate = true)
        }
        if (wasRebound) {
            for (other in slots.values) {
                if (other.config.id != siteId && other.searchStartedForToken != currentSearchToken) {
                    other.reloadCounter = 0
                    other.activeSlotToken = currentSearchToken
                    other.uploadConfirmedForToken = ""
                    other.injectDispatchedUrl = ""
                    launchSearchOnSlot(other)
                }
            }
        }
    }

    fun onContainerAttached() {
        val hasImg = currentImage != null
        for (slot in slots.values) {
            runCatching {
                slot.webView.onResume()
                slot.webView.resumeTimers()
            }
            if (WebSearchDispatchPolicy.shouldStartSlotsForSync(hasImg, currentSearchToken, slot.searchStartedForToken)) {
                if (slot.activeSlotToken.isEmpty()) {
                    slot.activeSlotToken = currentSearchToken
                }
                launchSearchOnSlot(slot)
            }
        }
    }

    fun openUrlInActiveOrSite(siteId: String, url: String) {
        val slot = slots[siteId] ?: slots.values.firstOrNull() ?: return
        val slotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
        slot.uploadConfirmedForToken = slotToken
        slot.injectDispatchedUrl = url
        slot.awaitingNavigationStart = false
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
        latestSearchRequestSeq += 1
        currentImage = null
        currentImageBase64 = ""
        currentSearchToken = ""
        for (slot in slots.values) {
            slot.reloadCounter = 0
            slot.activeSlotToken = ""
            slot.uploadConfirmedForToken = ""
            slot.injectDispatchedUrl = ""
            slot.searchStartedForToken = ""
            slot.awaitingNavigationStart = false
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
        latestSearchRequestSeq += 1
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
        if (slot.activeSlotToken.isEmpty()) {
            slot.activeSlotToken = currentSearchToken
        }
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
        slot.awaitingNavigationStart = true
        slot.injectDispatchedUrl = ""
        updateState(site.id) {
            it.copy(status = SiteLoadStatus.LOADING, progress = 5, message = "正在连接 ${site.name}...")
        }
        slot.webView.stopLoading()
        slot.webView.loadUrl(site.url)
    }

    private fun launchDirectMultipartUpload(slot: SiteSlot) {
        val site = slot.config
        val img = currentImage ?: return
        val slotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
        slot.activeSlotToken = slotToken
        slot.searchStartedForToken = currentSearchToken
        slot.uploadConfirmedForToken = slotToken
        slot.awaitingNavigationStart = false
        slot.clearHistoryOnResultFinish = true
        updateState(site.id) {
            it.copy(status = SiteLoadStatus.SEARCHING, progress = 15, message = "正在向 ${site.name} 直传图片...")
        }
        val uploadName = WebSearchDispatchPolicy.sanitizeUploadFileName(img.displayName)
        val html = WebViewUploadScripts.buildDirectMultipartBootstrapHtml(
            site = site,
            fileName = uploadName,
            darkTheme = isDarkTheme,
        )
        slot.webView.stopLoading()
        slot.webView.loadDataWithBaseURL(site.url, html, "text/html", "UTF-8", site.url)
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
            allowFileAccess = false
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
                if (!request.hasGesture()) {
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
                if (WebSearchDispatchPolicy.isIgnorablePageUrl(url)) {
                    return
                }
                slot.awaitingNavigationStart = false
                val slotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
                if (slot.uploadConfirmedForToken != slotToken) {
                    slot.injectDispatchedUrl = ""
                }
                updateState(site.id) {
                    it.copy(
                        currentUrl = url.orEmpty(),
                        canGoBack = view?.canGoBack() == true,
                        status = if (slotToken.isNotEmpty() && slot.uploadConfirmedForToken == slotToken) {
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
                val isDirectMultipart = slot.config.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST &&
                    slot.config.postActionUrl.isNotBlank()
                if (WebSearchDispatchPolicy.shouldIgnorePageFinished(
                        url = currentUrl,
                        awaitingNavigationStart = slot.awaitingNavigationStart,
                        isDirectMultipart = isDirectMultipart,
                    )
                ) {
                    return
                }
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

                val slotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
                if (slot.uploadConfirmedForToken != slotToken) {
                    if (slot.injectDispatchedUrl != currentUrl) {
                        slot.injectDispatchedUrl = currentUrl
                        val uploadName = WebSearchDispatchPolicy.sanitizeUploadFileName(img.displayName)
                        val injectJs = WebViewUploadScripts.buildAutoInjectScript(
                            site = slot.config,
                            fileName = uploadName,
                            uploadToken = slotToken,
                        )
                        updateState(site.id) {
                            it.copy(
                                status = SiteLoadStatus.LOADING,
                                progress = 85,
                                message = "正在向 ${slot.config.name} 填入图片...",
                                currentUrl = currentUrl,
                                canGoBack = view?.canGoBack() == true,
                            )
                        }
                        view?.evaluateJavascript(injectJs, null)
                    }
                } else {
                    val isBootstrapPage = isDirectMultipart &&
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
                                            "SauceNAO 今日额度已用尽：可切换其他标签页（Ascii2d/Google/Yandex）、点「AI 溯源」，或在「设置」填入免费 API Key 提升每 30 秒及每日额度"
                                        } else {
                                            "SauceNAO 触发 30 秒频次限制，请稍后刷新/切换其他标签页，或在「设置」填入免费 API Key 提升额度"
                                        },
                                    )
                                }
                            } else {
                                scheduleResultExtraction(slot, slotToken, delayMs = 150L)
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
                            scheduleResultExtraction(slot, slotToken, delayMs = 250L)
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
                    val slot = slots[site.id]
                    if (slot != null) {
                        slot.awaitingNavigationStart = false
                        val slotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
                        if (slot.uploadConfirmedForToken != slotToken) {
                            slot.injectDispatchedUrl = ""
                        }
                    }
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
                    val slotToken = slot?.activeSlotToken?.ifBlank { currentSearchToken } ?: currentSearchToken
                    slot?.uploadConfirmedForToken = slotToken
                    updateState(site.id) {
                        it.copy(status = SiteLoadStatus.SEARCHING, message = "已自动填入当前图片")
                    }
                    filePathCallback.onReceiveValue(arrayOf(img.webContentUri))
                    if (slot != null) {
                        scheduleResultExtraction(slot, slotToken, delayMs = 1500L)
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
            val activeSlotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
            if ((token == currentSearchToken || token == activeSlotToken) && currentImage != null) {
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

    private fun isBridgeUploadAllowed(slot: SiteSlot?): Boolean {
        if (slot == null || currentImage == null || currentImageBase64.isEmpty()) return false
        val stateUrl = _tabStates.value[slot.config.id]?.currentUrl.orEmpty()
        val allowedHost = runCatching { Uri.parse(slot.config.url).host?.lowercase() }.getOrNull().orEmpty()
        val postHost = runCatching { Uri.parse(slot.config.postActionUrl).host?.lowercase() }.getOrNull().orEmpty()
        if (stateUrl.isNotBlank() && allowedHost.isNotBlank()) {
            val curHost = runCatching { Uri.parse(stateUrl).host?.lowercase() }.getOrNull().orEmpty()
            val matchesConfigured = curHost.isBlank() ||
                curHost == allowedHost || curHost.endsWith(".$allowedHost") ||
                (postHost.isNotBlank() && (curHost == postHost || curHost.endsWith(".$postHost")))
            if (!matchesConfigured) return false
        }
        return true
    }

    private inner class TracerJsBridge(private val siteId: String) {
        @JavascriptInterface
        fun getImageBase64(): String {
            val slot = slots[siteId] ?: return ""
            return if (isBridgeUploadAllowed(slot)) currentImageBase64 else ""
        }

        @JavascriptInterface
        fun getImageMime(): String = "image/jpeg"

        @JavascriptInterface
        fun getFileName(): String =
            WebSearchDispatchPolicy.sanitizeUploadFileName(currentImage?.displayName ?: "query.jpg")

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
            val activeSlotToken = slot?.activeSlotToken?.ifBlank { currentSearchToken } ?: currentSearchToken
            val parsedStatus = when (state) {
                "SEARCHING" -> {
                    if (slot != null) slot.uploadConfirmedForToken = activeSlotToken
                    SiteLoadStatus.SEARCHING
                }
                "DONE" -> {
                    if (slot != null) slot.uploadConfirmedForToken = activeSlotToken
                    SiteLoadStatus.DONE
                }
                "NEED_ACTION" -> {
                    // Do not confirm upload on interstitial/challenge or missing-input states so subsequent page finishes re-inject.
                    if (slot != null) {
                        slot.uploadConfirmedForToken = ""
                        slot.injectDispatchedUrl = ""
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
                slot.webView.post {
                    scheduleResultExtraction(slot, activeSlotToken, delayMs = 1200L)
                }
            }
        }

        @JavascriptInterface
        fun onExtractedResults(searchToken: String, payloadJson: String) {
            val slot = slots[siteId] ?: return
            val activeSlotToken = slot.activeSlotToken.ifBlank { currentSearchToken }
            if (searchToken != currentSearchToken && searchToken != activeSlotToken) return
            val img = currentImage ?: return
            val candidate = WebResultExtractor.parseExtractedPayload(slot.config.id, slot.config.name, payloadJson)
                ?: return
            _extractedResults.tryEmit(img to candidate)
        }
    }
}
