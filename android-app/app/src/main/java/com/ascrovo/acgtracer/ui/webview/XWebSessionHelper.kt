package com.ascrovo.acgtracer.ui.webview

import android.annotation.SuppressLint
import android.content.Context
import android.webkit.CookieManager
import android.webkit.WebView
import android.webkit.WebViewClient
import com.ascrovo.acgtracer.util.FollowCheckState
import com.ascrovo.acgtracer.util.FollowUiState
import com.ascrovo.acgtracer.util.SocialFollowLogic
import com.ascrovo.acgtracer.util.XDomProbeResult
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.delay
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.util.concurrent.ConcurrentHashMap
import kotlin.coroutines.resume

private data class CachedXFollowState(
    val uiState: FollowUiState,
    val timestampMs: Long,
)

/**
 * Checks X (Twitter) follow status and clicks the genuine Follow / Unfollow controls inside a
 * hidden WebView backed by the user's real WebView session cookies. Never forges anti-bot tokens.
 */
class XWebSessionHelper(
    private val context: Context,
) {
    private val mutex = Mutex()
    private val cache = ConcurrentHashMap<String, CachedXFollowState>()
    private var hiddenWebView: WebView? = null

    fun isXCookiePresent(): Boolean {
        val cm = CookieManager.getInstance()
        return SocialFollowLogic.hasXAuthCookies(cm.getCookie("https://x.com")) ||
            SocialFollowLogic.hasXAuthCookies(cm.getCookie("https://twitter.com"))
    }

    fun expireXCookies() {
        val cm = CookieManager.getInstance()
        val domains = listOf("https://x.com", "https://.x.com", "https://twitter.com", "https://.twitter.com")
        val keys = listOf("auth_token", "ct0", "twid")
        for (domain in domains) {
            for (k in keys) {
                cm.setCookie(domain, "$k=; Max-Age=0; Path=/")
            }
        }
        cm.flush()
        cache.clear()
    }

    fun expirePixivCookies() {
        val cm = CookieManager.getInstance()
        val domains = listOf(
            "https://www.pixiv.net",
            "https://pixiv.net",
            "https://.pixiv.net",
            "https://accounts.pixiv.net",
        )
        for (domain in domains) {
            cm.setCookie(domain, "PHPSESSID=; Max-Age=0; Path=/")
        }
        cm.flush()
    }

    fun updateCachedState(handle: String, state: FollowUiState) {
        val key = handle.trim().removePrefix("@").lowercase()
        if (key.isEmpty()) return
        cache[key] = CachedXFollowState(state, System.currentTimeMillis())
    }

    suspend fun checkFollowStatus(handle: String, forceRefresh: Boolean = false): FollowUiState {
        val cleanHandle = handle.trim().removePrefix("@")
        if (cleanHandle.isEmpty()) {
            return FollowUiState(FollowCheckState.ERROR, "缺少 X 账号 Handle")
        }
        if (!isXCookiePresent()) {
            return FollowUiState(FollowCheckState.NOT_LINKED, "尚未登录 X 账号")
        }
        val key = cleanHandle.lowercase()
        if (!forceRefresh) {
            cache[key]?.let { hit ->
                if (System.currentTimeMillis() - hit.timestampMs <= CACHE_TTL_MS) {
                    return hit.uiState
                }
                cache.remove(key)
            }
        }

        return mutex.withLock {
            if (!forceRefresh) {
                cache[key]?.let { hit ->
                    if (System.currentTimeMillis() - hit.timestampMs <= CACHE_TTL_MS) {
                        return@withLock hit.uiState
                    }
                }
            }
            val result = withContext(Dispatchers.Main) {
                val wv = getOrCreateWebViewLocked()
                wv.loadUrl("https://x.com/$cleanHandle")
                pollForProfileState(wv, cleanHandle)
            }
            if (result.state == FollowCheckState.FOLLOWING ||
                result.state == FollowCheckState.NOT_FOLLOWING ||
                result.state == FollowCheckState.NOT_LINKED
            ) {
                cache[key] = CachedXFollowState(result, System.currentTimeMillis())
            }
            result
        }
    }

    suspend fun performFollowAction(handle: String, follow: Boolean): FollowUiState {
        val cleanHandle = handle.trim().removePrefix("@")
        if (cleanHandle.isEmpty()) {
            return FollowUiState(FollowCheckState.ERROR, "缺少 X 账号 Handle")
        }
        if (!isXCookiePresent()) {
            return FollowUiState(FollowCheckState.NOT_LINKED, "尚未登录 X 账号")
        }

        return mutex.withLock {
            val result = withContext(Dispatchers.Main) {
                val wv = getOrCreateWebViewLocked()
                val curUrl = wv.url.orEmpty()
                val alreadyOnProfile = curUrl.contains("/$cleanHandle", ignoreCase = true)
                if (!alreadyOnProfile) {
                    wv.loadUrl("https://x.com/$cleanHandle")
                }

                val initialState = pollForProfileState(wv, cleanHandle)
                if (initialState.state != FollowCheckState.FOLLOWING &&
                    initialState.state != FollowCheckState.NOT_FOLLOWING
                ) {
                    return@withContext initialState
                }

                if (follow && initialState.state == FollowCheckState.FOLLOWING) {
                    return@withContext initialState
                }
                if (!follow && initialState.state == FollowCheckState.NOT_FOLLOWING) {
                    return@withContext initialState
                }

                val clickJs = if (follow) {
                    """
                    (function() {
                      var btn = document.querySelector('[data-testid$="-follow"]');
                      if (!btn) return 'missing';
                      btn.click();
                      return 'clicked';
                    })();
                    """.trimIndent()
                } else {
                    """
                    (function() {
                      var btn = document.querySelector('[data-testid$="-unfollow"]');
                      if (!btn) return 'missing';
                      btn.click();
                      return 'clicked';
                    })();
                    """.trimIndent()
                }
                val clickRes = evaluateJsSuspend(wv, clickJs).trim('"', ' ')
                if (clickRes != "clicked") {
                    return@withContext FollowUiState(
                        FollowCheckState.NEED_INTERACTION,
                        "需要在页面内手动操作",
                        resolvedUserId = cleanHandle,
                    )
                }

                if (!follow) {
                    repeat(6) {
                        delay(300L)
                        val confRes = evaluateJsSuspend(
                            wv,
                            """
                            (function() {
                              var c = document.querySelector('[data-testid="confirmationSheetConfirm"]');
                              if (!c) return 'wait';
                              c.click();
                              return 'confirmed';
                            })();
                            """.trimIndent(),
                        ).trim('"', ' ')
                        if (confRes == "confirmed") return@repeat
                    }
                }

                val targetExpected = if (follow) FollowCheckState.FOLLOWING else FollowCheckState.NOT_FOLLOWING
                repeat(10) {
                    delay(500L)
                    val probe = SocialFollowLogic.parseXDomProbeResult(evaluateJsSuspend(wv, X_DOM_PROBE_JS))
                    val mapped = mapProbeToUiState(probe, cleanHandle)
                    if (mapped.state == targetExpected) {
                        return@withContext mapped
                    }
                    if (mapped.state == FollowCheckState.NOT_LINKED ||
                        mapped.state == FollowCheckState.NEED_INTERACTION
                    ) {
                        return@withContext mapped
                    }
                }

                FollowUiState(
                    FollowCheckState.NEED_INTERACTION,
                    "X 未确认状态变化，请点此在页面内确认",
                    resolvedUserId = cleanHandle,
                )
            }

            if (result.state == FollowCheckState.FOLLOWING ||
                result.state == FollowCheckState.NOT_FOLLOWING
            ) {
                cache[cleanHandle.lowercase()] = CachedXFollowState(result, System.currentTimeMillis())
            }
            result
        }
    }

    fun destroy() {
        val wv = hiddenWebView ?: return
        hiddenWebView = null
        wv.post {
            runCatching {
                wv.stopLoading()
                wv.destroy()
            }
        }
    }

    @SuppressLint("SetJavaScriptEnabled")
    private fun getOrCreateWebViewLocked(): WebView {
        hiddenWebView?.let { return it }
        val wv = WebView(context.applicationContext)
        CookieManager.getInstance().apply {
            setAcceptCookie(true)
            setAcceptThirdPartyCookies(wv, true)
        }
        wv.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            useWideViewPort = true
            loadWithOverviewMode = true
            userAgentString = MOBILE_CHROME_UA
        }
        wv.webViewClient = object : WebViewClient() {}
        hiddenWebView = wv
        return wv
    }

    private suspend fun pollForProfileState(wv: WebView, handle: String): FollowUiState {
        repeat(18) { attempt ->
            delay(if (attempt == 0) 900L else 600L)
            val raw = evaluateJsSuspend(wv, X_DOM_PROBE_JS)
            val probe = SocialFollowLogic.parseXDomProbeResult(raw)
            when (probe.status) {
                "following", "not_following", "login_required", "challenge", "error" -> {
                    return mapProbeToUiState(probe, handle)
                }
            }
        }
        return FollowUiState(
            FollowCheckState.NEED_INTERACTION,
            "加载较慢，点此页内查看/关注",
            resolvedUserId = handle,
        )
    }

    private fun mapProbeToUiState(probe: XDomProbeResult, handle: String): FollowUiState {
        return when (probe.status) {
            "following" -> FollowUiState(
                state = FollowCheckState.FOLLOWING,
                detail = "已关注 @$handle",
                resolvedUserId = handle,
                resolvedName = probe.displayName,
            )
            "not_following" -> FollowUiState(
                state = FollowCheckState.NOT_FOLLOWING,
                detail = "尚未关注 @$handle",
                resolvedUserId = handle,
                resolvedName = probe.displayName,
            )
            "login_required" -> FollowUiState(
                state = FollowCheckState.NOT_LINKED,
                detail = "X 登录态已失效，请重新登录",
            )
            "challenge" -> FollowUiState(
                state = FollowCheckState.NEED_INTERACTION,
                detail = "需在 X 页面内完成验证",
                resolvedUserId = handle,
            )
            "error" -> FollowUiState(
                state = FollowCheckState.ERROR,
                detail = "未找到或无法访问 @$handle",
                resolvedUserId = handle,
            )
            else -> FollowUiState(
                state = FollowCheckState.NEED_INTERACTION,
                detail = "页内查看 @$handle",
                resolvedUserId = handle,
            )
        }
    }

    private suspend fun evaluateJsSuspend(wv: WebView, js: String): String {
        return suspendCancellableCoroutine { cont ->
            wv.evaluateJavascript(js) { res ->
                if (cont.isActive) cont.resume(res.orEmpty())
            }
        }
    }

    companion object {
        private const val CACHE_TTL_MS = 10 * 60 * 1000L
        private const val MOBILE_CHROME_UA =
            "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36"

        val X_DOM_PROBE_JS = """
            (function() {
              try {
                var href = (location.href || '');
                if (/\/i\/flow\/login|\/login\b/i.test(href)) {
                  return JSON.stringify({ status: 'login_required' });
                }
                if (/\/account\/access/i.test(href) || document.querySelector('[id*="arkose"], iframe[src*="arkose"], iframe[src*="turnstile"]')) {
                  return JSON.stringify({ status: 'challenge' });
                }
                var bodyTxt = document.body ? (document.body.innerText || '') : '';
                if (/This account doesn.?t exist|Account suspended|账号不存在|账号已被冻结/i.test(bodyTxt)) {
                  return JSON.stringify({ status: 'error' });
                }
                var nameEl = document.querySelector('[data-testid="UserName"]');
                var dispName = nameEl ? (nameEl.innerText || '').split('\n')[0].trim() : '';
                if (document.querySelector('[data-testid$="-unfollow"]')) {
                  return JSON.stringify({ status: 'following', displayName: dispName });
                }
                if (document.querySelector('[data-testid$="-follow"]')) {
                  return JSON.stringify({ status: 'not_following', displayName: dispName });
                }
                return JSON.stringify({ status: 'loading' });
              } catch (e) {
                return JSON.stringify({ status: 'loading' });
              }
            })();
        """.trimIndent()

        val X_SELF_HANDLE_JS = """
            (function() {
              try {
                var a = document.querySelector('[data-testid="AppTabBar_Profile_Link"]');
                var href = a ? (a.getAttribute('href') || '') : '';
                var m = href.match(/^\/([A-Za-z0-9_]{1,30})/);
                return m ? m[1] : '';
              } catch (e) {
                return '';
              }
            })();
        """.trimIndent()
    }
}
