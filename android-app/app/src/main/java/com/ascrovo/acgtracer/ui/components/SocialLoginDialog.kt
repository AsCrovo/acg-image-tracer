package com.ascrovo.acgtracer.ui.components

import android.annotation.SuppressLint
import android.view.ViewGroup
import android.webkit.CookieManager
import android.webkit.WebChromeClient
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import com.ascrovo.acgtracer.network.PixivAccountClient
import com.ascrovo.acgtracer.ui.webview.XWebSessionHelper
import com.ascrovo.acgtracer.util.SocialFollowLogic
import com.ascrovo.acgtracer.util.SocialPlatform
import com.ascrovo.acgtracer.util.XDomProbeResult

/**
 * In-app WebView dialog for:
 * 1) Genuine Pixiv / X login without leaving the app (reading cookies directly from CookieManager).
 * 2) Direct in-app X author profile interaction when X requires verification or manual click.
 */
@SuppressLint("SetJavaScriptEnabled")
@Composable
fun SocialWebDialog(
    platform: SocialPlatform,
    profileUrl: String? = null,
    profileHandle: String = "",
    onDismiss: () -> Unit,
    onPixivSessionCaptured: (phpSessId: String) -> Unit = {},
    onXLoginCaptured: (handle: String) -> Unit = {},
    onProfileProbeOnClose: (handle: String, probe: XDomProbeResult) -> Unit = { _, _ -> },
) {
    val context = LocalContext.current
    val isProfileMode = !profileUrl.isNullOrBlank()
    val startUrl = profileUrl ?: when (platform) {
        SocialPlatform.PIXIV -> "https://accounts.pixiv.net/login"
        SocialPlatform.X -> "https://x.com/i/flow/login"
    }

    var pageProgress by remember { mutableIntStateOf(0) }
    var currentUrl by remember { mutableStateOf(startUrl) }
    var sessionDetected by remember { mutableStateOf(false) }

    val webView = remember(startUrl) {
        WebView(context).apply {
            layoutParams = ViewGroup.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            )
            val wv = this
            CookieManager.getInstance().apply {
                setAcceptCookie(true)
                setAcceptThirdPartyCookies(wv, true)
            }
            settings.apply {
                javaScriptEnabled = true
                domStorageEnabled = true
                useWideViewPort = true
                loadWithOverviewMode = true
                mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
                userAgentString =
                    "Mozilla/5.0 (Linux; Android 15; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36"
            }
            loadUrl(startUrl)
        }
    }

    fun inspectCookies(): String {
        val cm = CookieManager.getInstance()
        return if (platform == SocialPlatform.PIXIV) {
            val raw = cm.getCookie("https://www.pixiv.net").orEmpty()
            val sid = PixivAccountClient.normalizePhpSessId(raw)
            if (PixivAccountClient.extractUserIdFromPhpSessId(sid).isNotBlank()) sid else ""
        } else {
            val ok = SocialFollowLogic.hasXAuthCookies(cm.getCookie("https://x.com")) ||
                SocialFollowLogic.hasXAuthCookies(cm.getCookie("https://twitter.com"))
            if (ok) "ok" else ""
        }
    }

    DisposableEffect(webView) {
        webView.webChromeClient = object : WebChromeClient() {
            override fun onProgressChanged(view: WebView?, newProgress: Int) {
                pageProgress = newProgress
            }
        }
        webView.webViewClient = object : WebViewClient() {
            override fun onPageFinished(view: WebView?, url: String?) {
                runCatching { CookieManager.getInstance().flush() }
                currentUrl = url.orEmpty()
                sessionDetected = inspectCookies().isNotBlank()
            }
        }
        onDispose {
            runCatching {
                webView.stopLoading()
                webView.destroy()
            }
        }
    }

    Dialog(
        onDismissRequest = {
            if (isProfileMode && platform == SocialPlatform.X) {
                webView.evaluateJavascript(XWebSessionHelper.X_DOM_PROBE_JS) { raw ->
                    onProfileProbeOnClose(profileHandle, SocialFollowLogic.parseXDomProbeResult(raw.orEmpty()))
                    onDismiss()
                }
            } else {
                onDismiss()
            }
        },
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            shape = RoundedCornerShape(20.dp),
            color = MaterialTheme.colorScheme.surface,
            tonalElevation = 6.dp,
            modifier = Modifier
                .fillMaxWidth(0.95f)
                .fillMaxHeight(0.88f),
        ) {
            Column(modifier = Modifier.fillMaxSize()) {
                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = when {
                                isProfileMode -> "X 作者主页${profileHandle.takeIf { it.isNotBlank() }?.let { " · @$it" }.orEmpty()}"
                                platform == SocialPlatform.PIXIV -> "登录 Pixiv 账号"
                                else -> "登录 X (Twitter) 账号"
                            },
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = when {
                                isProfileMode -> "可在应用内直接点击关注或完成人机确认"
                                sessionDetected -> "已检测到登录凭证，可点击底部「同步登录状态」"
                                else -> "登录完成后点击底部「已完成登录，同步状态」"
                            },
                            style = MaterialTheme.typography.labelSmall,
                            color = if (sessionDetected) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                MaterialTheme.colorScheme.onSurfaceVariant
                            },
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    TextButton(
                        onClick = {
                            if (isProfileMode && platform == SocialPlatform.X) {
                                webView.evaluateJavascript(XWebSessionHelper.X_DOM_PROBE_JS) { raw ->
                                    onProfileProbeOnClose(
                                        profileHandle,
                                        SocialFollowLogic.parseXDomProbeResult(raw.orEmpty()),
                                    )
                                    onDismiss()
                                }
                            } else {
                                onDismiss()
                            }
                        },
                    ) {
                        Text("关闭", maxLines = 1, softWrap = false)
                    }
                }

                HorizontalDivider()

                Box(modifier = Modifier.weight(1f).fillMaxWidth()) {
                    AndroidView(
                        factory = { webView },
                        modifier = Modifier.fillMaxSize(),
                    )
                    if (pageProgress in 1..95) {
                        CircularProgressIndicator(
                            modifier = Modifier
                                .align(Alignment.TopEnd)
                                .padding(10.dp)
                                .size(20.dp),
                            strokeWidth = 2.dp,
                        )
                    }
                }

                HorizontalDivider()

                Row(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 10.dp),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    if (isProfileMode) {
                        OutlinedButton(
                            onClick = { webView.reload() },
                        ) {
                            Text("刷新", maxLines = 1, softWrap = false)
                        }
                        Spacer(Modifier.weight(1f))
                        Button(
                            onClick = {
                                webView.evaluateJavascript(XWebSessionHelper.X_DOM_PROBE_JS) { raw ->
                                    onProfileProbeOnClose(
                                        profileHandle,
                                        SocialFollowLogic.parseXDomProbeResult(raw.orEmpty()),
                                    )
                                    onDismiss()
                                }
                            },
                        ) {
                            Text("完成并同步状态", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                        }
                    } else {
                        OutlinedButton(
                            onClick = { webView.reload() },
                        ) {
                            Text("刷新", maxLines = 1, softWrap = false)
                        }
                        Button(
                            onClick = {
                                CookieManager.getInstance().flush()
                                val captured = inspectCookies()
                                if (platform == SocialPlatform.PIXIV) {
                                    val sid = captured.ifBlank {
                                        PixivAccountClient.normalizePhpSessId(
                                            CookieManager.getInstance().getCookie("https://www.pixiv.net").orEmpty(),
                                        )
                                    }
                                    onPixivSessionCaptured(sid)
                                } else {
                                    webView.evaluateJavascript(XWebSessionHelper.X_SELF_HANDLE_JS) { rawHandle ->
                                        val handle = rawHandle.orEmpty().trim('"', ' ')
                                        onXLoginCaptured(handle)
                                    }
                                }
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(
                                text = "已完成登录，同步状态",
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }
    }
}
