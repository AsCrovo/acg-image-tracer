package com.ascrovo.acgtracer.ui

import android.content.ClipData
import android.content.ClipboardManager
import android.net.Uri
import android.view.ViewGroup
import android.webkit.ValueCallback
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.itemsIndexed
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.ExtendedFloatingActionButton
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryScrollableTabRow
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import coil3.compose.AsyncImage
import com.ascrovo.acgtracer.AcgTracerApp
import com.ascrovo.acgtracer.data.AppLaunchSettings
import com.ascrovo.acgtracer.data.AppThemeMode
import com.ascrovo.acgtracer.data.ConnectionMode
import com.ascrovo.acgtracer.data.FilenameMatchSettings
import com.ascrovo.acgtracer.data.RelaySafetyPolicy
import com.ascrovo.acgtracer.data.RelaySettings
import com.ascrovo.acgtracer.data.SauceNaoKeySupport
import com.ascrovo.acgtracer.data.SauceNaoSettings
import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.ServerConnectionSettings
import com.ascrovo.acgtracer.data.SocialAccountSettings
import com.ascrovo.acgtracer.data.TraceHistoryLogic
import com.ascrovo.acgtracer.network.FilenameMetadataEnricher
import com.ascrovo.acgtracer.network.OriginalImageDownloader
import com.ascrovo.acgtracer.network.PixivAccountClient
import com.ascrovo.acgtracer.network.ProxyRelayResponse
import com.ascrovo.acgtracer.network.Stage1Result
import com.ascrovo.acgtracer.network.Stage2Result
import com.ascrovo.acgtracer.ui.components.AiAssistBottomSheet
import com.ascrovo.acgtracer.ui.components.AuthorFollowActionPill
import com.ascrovo.acgtracer.ui.components.CopyableIdChipsRow
import com.ascrovo.acgtracer.ui.components.FilenameMatchCompactBanner
import com.ascrovo.acgtracer.ui.components.FilenameMatchPrimaryView
import com.ascrovo.acgtracer.ui.components.HistoryFavoritesSheet
import com.ascrovo.acgtracer.ui.components.ImageCropDialog
import com.ascrovo.acgtracer.ui.components.RelayResultsSheet
import com.ascrovo.acgtracer.ui.components.ServerSettingsSheet
import com.ascrovo.acgtracer.ui.components.SiteManagerSheet
import com.ascrovo.acgtracer.ui.components.SocialWebDialog
import com.ascrovo.acgtracer.ui.components.TracerIcons
import com.ascrovo.acgtracer.ui.components.formatTrafficSize
import com.ascrovo.acgtracer.ui.components.openExternalUrl
import com.ascrovo.acgtracer.ui.webview.ParallelWebViewPool
import com.ascrovo.acgtracer.ui.webview.SiteLoadStatus
import com.ascrovo.acgtracer.ui.webview.WebViewUploadScripts
import com.ascrovo.acgtracer.ui.webview.XWebSessionHelper
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import com.ascrovo.acgtracer.util.FilenameClue
import com.ascrovo.acgtracer.util.FollowCheckState
import com.ascrovo.acgtracer.util.FollowTarget
import com.ascrovo.acgtracer.util.FollowUiState
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.ShareImageIngestor
import com.ascrovo.acgtracer.util.SocialFollowLogic
import com.ascrovo.acgtracer.util.SocialPlatform
import com.ascrovo.acgtracer.util.SourceAppContract
import com.ascrovo.acgtracer.util.WebExtractedCandidate
import com.ascrovo.acgtracer.util.WebResultExtractor
import kotlinx.coroutines.launch
import kotlin.math.roundToInt

@Composable
fun MainTracerScreen(
    sharedImages: List<PreparedSearchImage>,
    selectedImageIndex: Int,
    onSelectImageIndex: (Int) -> Unit,
    onUpdateCurrentImage: (PreparedSearchImage) -> Unit,
    onPickImageFromGallery: () -> Unit,
    onExitSearchToHome: () -> Unit,
    onRequestManualWebFileChooser: (ValueCallback<Array<Uri>>) -> Unit,
    serverRelayEnabled: Boolean,
    onSetServerRelayEnabled: (Boolean) -> Unit,
    sessionTrafficBytes: Long,
    onAddSessionTraffic: (Long) -> Unit,
    onResetSessionTraffic: () -> Unit,
    themeMode: AppThemeMode = AppThemeMode.SYSTEM,
    isDarkTheme: Boolean = false,
    onSelectThemeMode: (AppThemeMode) -> Unit = {},
    sourceAppPackage: String? = null,
    onReturnToSourceApp: () -> Unit = {},
    onImageUrlImported: (PreparedSearchImage) -> Unit = {},
) {
    val context = LocalContext.current
    val app = context.applicationContext as AcgTracerApp
    val scope = rememberCoroutineScope()
    val snackbarHostState = remember { SnackbarHostState() }

    val sites by app.settingsRepository.searchSitesFlow.collectAsState(initial = emptyList())
    val serverSettings by app.settingsRepository.serverSettingsFlow.collectAsState(initial = ServerConnectionSettings())
    val relayPrefs by app.settingsRepository.relayPreferencesFlow.collectAsState(initial = RelaySettings())
    val filenameMatchPrefs by app.settingsRepository.filenameMatchSettingsFlow.collectAsState(
        initial = FilenameMatchSettings(),
    )
    val appLaunchPrefs by app.settingsRepository.appLaunchSettingsFlow.collectAsState(
        initial = AppLaunchSettings(),
    )
    val socialAccountPrefs by app.settingsRepository.socialAccountSettingsFlow.collectAsState(
        initial = SocialAccountSettings(),
    )
    val sauceNaoPrefs by app.settingsRepository.sauceNaoSettingsFlow.collectAsState(
        initial = SauceNaoSettings(),
    )
    val proxyVpnStatus by app.proxyVpnDetector.status.collectAsState()
    val tunnelStatus by app.sshTunnel.status.collectAsState()
    val historyEntries by app.historyRepository.historyFlow.collectAsState()
    val favoriteArtists by app.historyRepository.favoriteArtistsFlow.collectAsState()
    val favoriteArtistKeys = remember(favoriteArtists) {
        favoriteArtists.map { it.artistKey }.toHashSet()
    }

    val enabledSites = remember(sites, sauceNaoPrefs.apiKey) {
        SauceNaoKeySupport.applyToSites(sites, sauceNaoPrefs.apiKey)
            .filter { it.enabled }
            .sortedBy { it.order }
    }
    var activeTabIndex by remember { mutableIntStateOf(0) }
    val safeTabIndex = activeTabIndex.coerceIn(0, (enabledSites.size - 1).coerceAtLeast(0))
    val activeSite: SearchSiteConfig? = enabledSites.getOrNull(safeTabIndex)

    val currentImage = sharedImages.getOrNull(selectedImageIndex)

    var webSearchBypassedImageIds by remember { mutableStateOf<Set<String>>(emptySet()) }
    var enrichedCluesByImageId by remember { mutableStateOf<Map<String, FilenameClue>>(emptyMap()) }
    var enrichingImageId by remember { mutableStateOf<String?>(null) }
    var enrichTriggerNonce by remember { mutableIntStateOf(0) }
    var pendingKeywordSearch by remember { mutableStateOf<Pair<String, String>?>(null) }
    var recordedFilenameHistoryIds by remember { mutableStateOf<Set<String>>(emptySet()) }
    var bestWebCandidateByImageId by remember { mutableStateOf<Map<String, WebExtractedCandidate>>(emptyMap()) }
    var enrichingWebImageId by remember { mutableStateOf<String?>(null) }
    val latestEnrichOnline by rememberUpdatedState(filenameMatchPrefs.enrichMetadataOnline)
    val latestAppLaunchPrefs by rememberUpdatedState(appLaunchPrefs)
    val latestSocialPrefs by rememberUpdatedState(socialAccountPrefs)

    val xWebHelper = remember { XWebSessionHelper(context) }
    var followStatesByKey by remember { mutableStateOf<Map<String, FollowUiState>>(emptyMap()) }
    var resolvedPixivUidByPid by remember { mutableStateOf<Map<String, String>>(emptyMap()) }
    var pendingUnfollowTarget by remember { mutableStateOf<FollowTarget?>(null) }
    var activeSocialLoginPlatform by remember { mutableStateOf<SocialPlatform?>(null) }
    var activeInAppXTarget by remember { mutableStateOf<FollowTarget?>(null) }
    var pixivVerifyLoading by remember { mutableStateOf(false) }
    var pixivVerifyMessage by remember { mutableStateOf<String?>(null) }

    val effectiveClue = currentImage?.let { enrichedCluesByImageId[it.id] ?: it.filenameClue }
    // Keep pause decision bound to ingest-time confidence so background MD5 confirmation doesn't reset live WebViews.
    val shouldPauseWebSearch = currentImage != null &&
        currentImage.filenameClue.matched &&
        currentImage.filenameClue.highConfidence &&
        filenameMatchPrefs.skipWebSearchOnMatch &&
        currentImage.id !in webSearchBypassedImageIds

    val webViewPool = remember {
        ParallelWebViewPool(context, onRequestManualFilePick = onRequestManualWebFileChooser)
    }
    val tabStates by webViewPool.tabStates.collectAsState()

    SideEffect {
        webViewPool.isDarkTheme = isDarkTheme
        webViewPool.onTryOpenNativeApp = { url ->
            val prefs = appLaunchPrefs
            if (prefs.preferNativeApp) {
                ExternalAppLauncher.tryLaunchNativeHandler(
                    context = context,
                    normalizedUrl = ExternalAppLauncher.normalizeUrlForLaunch(url),
                    preferredPixivPackage = prefs.preferredPixivPackage,
                )
            } else {
                false
            }
        }
    }

    DisposableEffect(Unit) {
        onDispose {
            webViewPool.destroyAll()
            xWebHelper.destroy()
        }
    }

    fun isSocialLinked(platform: SocialPlatform): Boolean = when (platform) {
        SocialPlatform.PIXIV -> latestSocialPrefs.isPixivLinked
        SocialPlatform.X -> latestSocialPrefs.isXLinked || xWebHelper.isXCookiePresent()
    }

    fun resolveFollowUiState(target: FollowTarget?): FollowUiState {
        if (target == null) return FollowUiState()
        if (!isSocialLinked(target.platform)) {
            return FollowUiState(FollowCheckState.NOT_LINKED)
        }
        followStatesByKey[target.cacheKey]?.let { return it }
        if (target.platform == SocialPlatform.PIXIV && target.accountId.isBlank() && target.fallbackPid.isNotBlank()) {
            resolvedPixivUidByPid[target.fallbackPid]?.let { uid ->
                followStatesByKey["pixiv:$uid"]?.let { return it }
            }
        }
        return FollowUiState(FollowCheckState.IDLE)
    }

    fun triggerCheckFollow(target: FollowTarget, forceRefresh: Boolean = false) {
        if (!isSocialLinked(target.platform)) {
            followStatesByKey = followStatesByKey + (target.cacheKey to FollowUiState(FollowCheckState.NOT_LINKED))
            return
        }
        val prevState = resolveFollowUiState(target).state
        if (prevState == FollowCheckState.CHECKING || prevState == FollowCheckState.UPDATING) return
        followStatesByKey = followStatesByKey + (target.cacheKey to FollowUiState(FollowCheckState.CHECKING))

        scope.launch {
            if (target.platform == SocialPlatform.PIXIV) {
                val sess = latestSocialPrefs.pixivPhpSessId
                var uid = target.accountId
                if (uid.isBlank() && target.fallbackPid.isNotBlank()) {
                    uid = resolvedPixivUidByPid[target.fallbackPid].orEmpty()
                    if (uid.isBlank()) {
                        val resolved = app.pixivAccountClient.resolveAuthorIdByPid(target.fallbackPid, sess)
                        if (resolved != null) {
                            uid = resolved.first
                            resolvedPixivUidByPid = resolvedPixivUidByPid + (target.fallbackPid to uid)
                        }
                    }
                }
                if (uid.isBlank()) {
                    followStatesByKey = followStatesByKey + (
                        target.cacheKey to FollowUiState(FollowCheckState.ERROR, "未解析出 Pixiv 作者 ID")
                    )
                    return@launch
                }
                val res = app.pixivAccountClient.checkFollowStatus(uid, sess, forceRefresh)
                val uiState = res.fold(
                    onSuccess = { info ->
                        FollowUiState(
                            state = if (info.isFollowed) FollowCheckState.FOLLOWING else FollowCheckState.NOT_FOLLOWING,
                            resolvedUserId = uid,
                            resolvedName = info.userName,
                        )
                    },
                    onFailure = { exc ->
                        FollowUiState(FollowCheckState.ERROR, exc.message ?: "检测失败", resolvedUserId = uid)
                    },
                )
                followStatesByKey = followStatesByKey + ("pixiv:$uid" to uiState) + (target.cacheKey to uiState)
            } else {
                val st = xWebHelper.checkFollowStatus(target.accountId, forceRefresh)
                followStatesByKey = followStatesByKey + (target.cacheKey to st)
            }
        }
    }

    fun triggerFollowMutation(target: FollowTarget, follow: Boolean) {
        if (!isSocialLinked(target.platform)) {
            activeSocialLoginPlatform = target.platform
            return
        }
        followStatesByKey = followStatesByKey + (target.cacheKey to FollowUiState(FollowCheckState.UPDATING))
        scope.launch {
            if (target.platform == SocialPlatform.PIXIV) {
                val sess = latestSocialPrefs.pixivPhpSessId
                var uid = target.accountId.ifBlank { resolvedPixivUidByPid[target.fallbackPid].orEmpty() }
                if (uid.isBlank() && target.fallbackPid.isNotBlank()) {
                    val resolved = app.pixivAccountClient.resolveAuthorIdByPid(target.fallbackPid, sess)
                    if (resolved != null) {
                        uid = resolved.first
                        resolvedPixivUidByPid = resolvedPixivUidByPid + (target.fallbackPid to uid)
                    }
                }
                if (uid.isBlank()) {
                    followStatesByKey = followStatesByKey + (
                        target.cacheKey to FollowUiState(FollowCheckState.ERROR, "未解析出 Pixiv 作者 ID")
                    )
                    snackbarHostState.showSnackbar("未解析出 Pixiv 作者 ID，请重试")
                    return@launch
                }
                val res = app.pixivAccountClient.setFollow(uid, follow, sess)
                res.fold(
                    onSuccess = {
                        val next = FollowUiState(
                            state = if (follow) FollowCheckState.FOLLOWING else FollowCheckState.NOT_FOLLOWING,
                            resolvedUserId = uid,
                        )
                        followStatesByKey = followStatesByKey + ("pixiv:$uid" to next) + (target.cacheKey to next)
                        snackbarHostState.showSnackbar(
                            if (follow) "已关注 Pixiv 作者 ($uid)" else "已取消关注 Pixiv 作者 ($uid)",
                        )
                    },
                    onFailure = { exc ->
                        val next = FollowUiState(FollowCheckState.ERROR, exc.message ?: "操作失败", resolvedUserId = uid)
                        followStatesByKey = followStatesByKey + ("pixiv:$uid" to next) + (target.cacheKey to next)
                        snackbarHostState.showSnackbar("Pixiv 操作失败：${exc.message}")
                    },
                )
            } else {
                val st = xWebHelper.performFollowAction(target.accountId, follow)
                followStatesByKey = followStatesByKey + (target.cacheKey to st)
                if (st.state == FollowCheckState.NEED_INTERACTION) {
                    activeInAppXTarget = target
                } else if (st.state == FollowCheckState.FOLLOWING || st.state == FollowCheckState.NOT_FOLLOWING) {
                    snackbarHostState.showSnackbar(
                        if (st.state == FollowCheckState.FOLLOWING) {
                            "已在 X 关注 @${target.accountId}"
                        } else {
                            "已取消关注 @${target.accountId}"
                        },
                    )
                }
            }
        }
    }

    fun verifyAndSavePixivSession(rawCookie: String) {
        val cleaned = PixivAccountClient.normalizePhpSessId(rawCookie)
        if (cleaned.isBlank()) {
            pixivVerifyMessage = "❌ 未识别到 PHPSESSID，请完成网页登录或粘贴完整 Cookie"
            return
        }
        scope.launch {
            pixivVerifyLoading = true
            pixivVerifyMessage = null
            try {
                val res = app.pixivAccountClient.verifyLogin(cleaned)
                res.fold(
                    onSuccess = { identity ->
                        app.pixivAccountClient.clearCache()
                        app.settingsRepository.saveSocialAccountSettings(
                            latestSocialPrefs.copy(
                                pixivPhpSessId = cleaned,
                                pixivAccountName = identity.userName.ifBlank { "UID:${identity.userId}" },
                                pixivUserId = identity.userId,
                            ),
                        )
                        followStatesByKey = followStatesByKey.filterKeys { !it.startsWith("pixiv:") }
                        pixivVerifyMessage = "✅ Pixiv 已登录：${identity.userName.ifBlank { identity.userId }}"
                        snackbarHostState.showSnackbar(pixivVerifyMessage!!)
                    },
                    onFailure = { exc ->
                        pixivVerifyMessage = "❌ ${exc.message}"
                    },
                )
            } finally {
                pixivVerifyLoading = false
            }
        }
    }

    fun disconnectSocialAccount(platform: SocialPlatform) {
        scope.launch {
            if (platform == SocialPlatform.PIXIV) {
                xWebHelper.expirePixivCookies()
                app.pixivAccountClient.clearCache()
                app.settingsRepository.saveSocialAccountSettings(
                    latestSocialPrefs.copy(
                        pixivPhpSessId = "",
                        pixivAccountName = "",
                        pixivUserId = "",
                    ),
                )
                followStatesByKey = followStatesByKey.filterKeys { !it.startsWith("pixiv:") }
                pixivVerifyMessage = null
                snackbarHostState.showSnackbar("已退出 Pixiv 账号联动")
            } else {
                xWebHelper.expireXCookies()
                app.settingsRepository.saveSocialAccountSettings(
                    latestSocialPrefs.copy(
                        xLoggedIn = false,
                        xAccountHandle = "",
                    ),
                )
                followStatesByKey = followStatesByKey.filterKeys { !it.startsWith("x:") }
                snackbarHostState.showSnackbar("已清除 X 登录态")
            }
        }
    }

    LaunchedEffect(enabledSites, activeSite?.id) {
        if (enabledSites.isNotEmpty()) {
            webViewPool.syncSites(enabledSites, activeSite?.id ?: enabledSites.first().id)
        }
    }

    LaunchedEffect(webViewPool) {
        webViewPool.extractedResults.collect { (img, candidate) ->
            if (img.filenameClue.matched && img.filenameClue.highConfidence && !candidate.confirmedByNavigation) {
                return@collect
            }
            val prev = bestWebCandidateByImageId[img.id]
            if (!WebResultExtractor.shouldReplaceWebCandidate(prev, candidate)) {
                return@collect
            }
            bestWebCandidateByImageId = bestWebCandidateByImageId + (img.id to candidate)
            val stableSeed = "${img.displayName}_${img.originalFile.length()}"
            val method = if (candidate.confirmedByNavigation) "web_nav" else "web_${candidate.siteId}"
            val fallbackTitle = if (candidate.pid.isNotBlank()) "${candidate.platform} #${candidate.pid}" else ""
            app.historyRepository.recordTrace(
                displayName = img.displayName,
                imageFile = img.webSearchFile,
                artist = candidate.artist,
                platform = candidate.platform.ifBlank { candidate.siteName },
                sourceUrl = candidate.sourceUrl,
                title = candidate.title.ifBlank { fallbackTitle },
                sourceMethod = method,
                similarity = candidate.similarity,
                stableSeed = stableSeed,
                pid = candidate.pid,
                authorId = candidate.authorId,
                originalSourceUrl = candidate.originalSourceUrl,
                originalPlatform = candidate.originalPlatform,
            )
            if (latestEnrichOnline) {
                val clueForEnrich = WebResultExtractor.toFilenameClueForEnrichment(candidate)
                if (clueForEnrich != null) {
                    enrichingWebImageId = img.id
                    scope.launch {
                        try {
                            val enriched = FilenameMetadataEnricher.enrich(clueForEnrich)
                            val hasUpdates = enriched.artist != clueForEnrich.artist ||
                                enriched.authorId != clueForEnrich.authorId ||
                                enriched.originalSourceUrl != clueForEnrich.originalSourceUrl ||
                                enriched.title != clueForEnrich.title ||
                                enriched.work.isNotBlank()
                            if (hasUpdates) {
                                val currentBest = bestWebCandidateByImageId[img.id]
                                if (currentBest != null && currentBest.sourceUrl == candidate.sourceUrl) {
                                    val resolvedPid = if (
                                        enriched.originalPlatform in setOf("Pixiv", "X/Twitter") &&
                                        enriched.pid.isNotBlank()
                                    ) {
                                        enriched.pid
                                    } else {
                                        currentBest.pid.ifBlank { enriched.pid }
                                    }
                                    val resolvedAuthorId = when {
                                        enriched.originalPlatform == "Pixiv" &&
                                            enriched.authorId.isNotBlank() &&
                                            enriched.authorId.all { it.isDigit() } -> enriched.authorId
                                        enriched.originalPlatform == "X/Twitter" &&
                                            enriched.authorId.isNotBlank() -> enriched.authorId
                                        else -> currentBest.authorId.ifBlank { enriched.authorId }
                                    }
                                    val currentArtistLooksPrefixed = Regex(
                                        """^(?:twitter|x)\s+@""",
                                        RegexOption.IGNORE_CASE,
                                    ).containsMatchIn(currentBest.artist.trim())
                                    val shouldTakeEnrichedArtist = enriched.artist.isNotBlank() && (
                                        currentBest.artist.isBlank() ||
                                            currentArtistLooksPrefixed ||
                                            (enriched.originalPlatform == "Pixiv" &&
                                                enriched.authorId.isNotBlank() &&
                                                enriched.artist != currentBest.artist)
                                    )
                                    val merged = currentBest.copy(
                                        pid = resolvedPid,
                                        artist = if (shouldTakeEnrichedArtist) {
                                            enriched.artist
                                        } else {
                                            currentBest.artist
                                        },
                                        authorId = resolvedAuthorId,
                                        title = currentBest.title.ifBlank { enriched.title.ifBlank { enriched.work } },
                                        originalSourceUrl = currentBest.originalSourceUrl.ifBlank { enriched.originalSourceUrl },
                                        originalPlatform = currentBest.originalPlatform.ifBlank { enriched.originalPlatform },
                                    )
                                    bestWebCandidateByImageId = bestWebCandidateByImageId + (img.id to merged)
                                    app.historyRepository.recordTrace(
                                        displayName = img.displayName,
                                        imageFile = img.webSearchFile,
                                        artist = merged.artist,
                                        platform = merged.platform.ifBlank { merged.siteName },
                                        sourceUrl = merged.sourceUrl,
                                        title = merged.title.ifBlank { fallbackTitle },
                                        sourceMethod = method,
                                        similarity = merged.similarity,
                                        stableSeed = stableSeed,
                                        pid = merged.pid,
                                        authorId = merged.authorId,
                                        originalSourceUrl = merged.originalSourceUrl,
                                        originalPlatform = merged.originalPlatform,
                                    )
                                }
                            }
                        } finally {
                            if (enrichingWebImageId == img.id) {
                                enrichingWebImageId = null
                            }
                        }
                    }
                }
            }
        }
    }

    val currentLiveWebCandidate = currentImage?.let { bestWebCandidateByImageId[it.id] }
    val isWebSearchBypassedForCurrent =
        currentImage != null && currentImage.id in webSearchBypassedImageIds
    val preferWebOverFilenameBanner = WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
        clue = effectiveClue,
        liveWebCand = currentLiveWebCandidate,
        isWebSearchBypassed = isWebSearchBypassedForCurrent,
    )
    val activeFollowTarget = remember(
        currentImage?.id,
        effectiveClue,
        currentLiveWebCandidate,
        shouldPauseWebSearch,
        preferWebOverFilenameBanner,
    ) {
        if (currentImage == null) {
            null
        } else if (preferWebOverFilenameBanner && !shouldPauseWebSearch && currentLiveWebCandidate != null) {
            SocialFollowLogic.resolveFollowTarget(
                platform = currentLiveWebCandidate.platform,
                originalPlatform = currentLiveWebCandidate.originalPlatform,
                authorId = currentLiveWebCandidate.authorId,
                artist = currentLiveWebCandidate.artist,
                pid = currentLiveWebCandidate.pid,
                primaryUrl = currentLiveWebCandidate.preferredOpenUrl,
                secondaryUrl = currentLiveWebCandidate.sourceUrl,
            )
        } else if (shouldPauseWebSearch || effectiveClue?.matched == true) {
            val c = effectiveClue ?: currentImage.filenameClue
            SocialFollowLogic.resolveFollowTarget(
                platform = c.platform,
                originalPlatform = c.originalPlatform,
                authorId = c.authorId,
                artist = c.artist,
                pid = c.pid,
                primaryUrl = c.primaryUrl,
                secondaryUrl = c.postUrl,
            )
        } else if (currentLiveWebCandidate != null) {
            SocialFollowLogic.resolveFollowTarget(
                platform = currentLiveWebCandidate.platform,
                originalPlatform = currentLiveWebCandidate.originalPlatform,
                authorId = currentLiveWebCandidate.authorId,
                artist = currentLiveWebCandidate.artist,
                pid = currentLiveWebCandidate.pid,
                primaryUrl = currentLiveWebCandidate.preferredOpenUrl,
                secondaryUrl = currentLiveWebCandidate.sourceUrl,
            )
        } else {
            null
        }
    }

    LaunchedEffect(
        activeFollowTarget?.cacheKey,
        socialAccountPrefs.autoCheckFollowStatus,
        socialAccountPrefs.pixivPhpSessId,
        socialAccountPrefs.xLoggedIn,
    ) {
        val target = activeFollowTarget ?: return@LaunchedEffect
        if (!socialAccountPrefs.autoCheckFollowStatus) return@LaunchedEffect
        if (isSocialLinked(target.platform) &&
            resolveFollowUiState(target).state == FollowCheckState.IDLE
        ) {
            triggerCheckFollow(target)
        }
    }

    LaunchedEffect(
        currentImage?.id,
        currentImage?.webSearchFile?.absolutePath,
        shouldPauseWebSearch,
        enabledSites.isNotEmpty(),
    ) {
        if (currentImage == null || shouldPauseWebSearch) {
            webViewPool.clearActiveSearch()
        } else {
            webViewPool.startParallelSearch(currentImage)
            if (enabledSites.isNotEmpty()) {
                pendingKeywordSearch?.let { (siteId, keywordUrl) ->
                    pendingKeywordSearch = null
                    webViewPool.openUrlInActiveOrSite(siteId, keywordUrl)
                }
            }
        }
    }

    LaunchedEffect(currentImage?.id, filenameMatchPrefs.enrichMetadataOnline, enrichTriggerNonce) {
        val img = currentImage
        if (img != null && img.filenameClue.matched) {
            if (filenameMatchPrefs.enrichMetadataOnline && img.id !in enrichedCluesByImageId) {
                enrichingImageId = img.id
                var clueToRecord = img.filenameClue
                try {
                    val enriched = FilenameMetadataEnricher.enrich(img.filenameClue)
                    enrichedCluesByImageId = enrichedCluesByImageId + (img.id to enriched)
                    clueToRecord = enriched
                } finally {
                    if (enrichingImageId == img.id) {
                        enrichingImageId = null
                    }
                }
                if (img.id !in recordedFilenameHistoryIds) {
                    recordedFilenameHistoryIds = recordedFilenameHistoryIds + img.id
                    app.historyRepository.recordTrace(
                        displayName = img.displayName,
                        imageFile = img.webSearchFile,
                        artist = clueToRecord.artist,
                        platform = clueToRecord.platform,
                        sourceUrl = clueToRecord.sourceUrl.ifBlank { clueToRecord.primaryUrl },
                        title = clueToRecord.title.ifBlank { clueToRecord.work },
                        sourceMethod = "filename",
                        similarity = if (clueToRecord.highConfidence) 100 else 80,
                        stableSeed = "${img.displayName}_${img.originalFile.length()}",
                        pid = clueToRecord.pid,
                        authorId = clueToRecord.authorId,
                        originalSourceUrl = clueToRecord.originalSourceUrl,
                        originalPlatform = clueToRecord.originalPlatform,
                    )
                }
            } else if (img.id !in recordedFilenameHistoryIds) {
                val c = enrichedCluesByImageId[img.id] ?: img.filenameClue
                recordedFilenameHistoryIds = recordedFilenameHistoryIds + img.id
                app.historyRepository.recordTrace(
                    displayName = img.displayName,
                    imageFile = img.webSearchFile,
                    artist = c.artist,
                    platform = c.platform,
                    sourceUrl = c.sourceUrl.ifBlank { c.primaryUrl },
                    title = c.title.ifBlank { c.work },
                    sourceMethod = "filename",
                    similarity = if (c.highConfidence) 100 else 80,
                    stableSeed = "${img.displayName}_${img.originalFile.length()}",
                    pid = c.pid,
                    authorId = c.authorId,
                    originalSourceUrl = c.originalSourceUrl,
                    originalPlatform = c.originalPlatform,
                )
            }
        }
    }

    LaunchedEffect(proxyVpnStatus.isAnyProxyOrVpnActive, relayPrefs.autoDisableOnVpn, serverRelayEnabled) {
        if (
            RelaySafetyPolicy.shouldAutoDisableRelay(
                vpnOrProxyActive = proxyVpnStatus.isAnyProxyOrVpnActive,
                autoDisableOnVpn = relayPrefs.autoDisableOnVpn,
                relayCurrentlyEnabled = serverRelayEnabled,
            )
        ) {
            onSetServerRelayEnabled(false)
            snackbarHostState.showSnackbar(
                "已检测到手机开启代理(${proxyVpnStatus.detail})，自动关闭服务器流量中转",
            )
        }
    }

    var showCropDialog by remember { mutableStateOf(false) }
    var showSiteManager by remember { mutableStateOf(false) }
    var showServerSettings by remember { mutableStateOf(false) }
    var showAiSheet by remember { mutableStateOf(false) }
    var showRelayResultsSheet by remember { mutableStateOf(false) }
    var showHistorySheet by remember { mutableStateOf(false) }
    var showUrlInputDialog by remember { mutableStateOf(false) }
    var urlInputDraft by remember { mutableStateOf("") }
    var urlDownloadLoading by remember { mutableStateOf(false) }
    var urlDownloadError by remember { mutableStateOf<String?>(null) }

    var aiStage1Loading by remember { mutableStateOf(false) }
    var aiStage1Result by remember(currentImage?.id) { mutableStateOf<Stage1Result?>(null) }
    var aiStage1Error by remember(currentImage?.id) { mutableStateOf<String?>(null) }
    var aiStage2Loading by remember { mutableStateOf(false) }
    var aiStage2Result by remember(currentImage?.id) { mutableStateOf<Stage2Result?>(null) }
    var aiStage2Error by remember(currentImage?.id) { mutableStateOf<String?>(null) }

    var relayLoading by remember { mutableStateOf(false) }
    var relayResult by remember(currentImage?.id) { mutableStateOf<ProxyRelayResponse?>(null) }
    var relayError by remember(currentImage?.id) { mutableStateOf<String?>(null) }

    var healthLoading by remember { mutableStateOf(false) }
    var healthMessage by remember { mutableStateOf<String?>(null) }

    // Back gesture steps back inside opened detail pages first, then exits search back to Home
    BackHandler(enabled = currentImage != null) {
        val canWebGoBack = activeSite != null && tabStates[activeSite.id]?.canGoBack == true
        if (canWebGoBack && activeSite != null) {
            webViewPool.goBack(activeSite.id)
        } else {
            onExitSearchToHome()
        }
    }

    fun triggerRelayToggle(enable: Boolean) {
        if (enable && relayPrefs.autoDisableOnVpn && proxyVpnStatus.isAnyProxyOrVpnActive) {
            scope.launch {
                snackbarHostState.showSnackbar(
                    "手机已开代理(${proxyVpnStatus.detail})，无需开启服务器中转",
                )
            }
            onSetServerRelayEnabled(false)
            return
        }
        onSetServerRelayEnabled(enable)
    }

    fun triggerDownloadOriginal(sourceUrl: String, artist: String = "") {
        scope.launch {
            snackbarHostState.showSnackbar("正在解析并下载高清原图...")
            val result = OriginalImageDownloader.downloadToGallery(
                context = context,
                sourceUrl = sourceUrl,
                preferredArtist = artist,
                pixivPhpSessId = latestSocialPrefs.pixivPhpSessId,
            )
            val msg = if (result.success) {
                "已保存原图到相册：${result.savedDisplayPath}"
            } else {
                "原图下载失败：${result.errorMessage}"
            }
            snackbarHostState.showSnackbar(msg)
        }
    }

    fun readClipboardUrl(): String = runCatching {
        val cm = context.getSystemService(ClipboardManager::class.java)
        val raw = cm?.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(context)?.toString().orEmpty().trim()
        if (OriginalImageDownloader.isHttpImageUrl(raw)) raw else ""
    }.getOrDefault("")

    fun triggerImportImageUrl(rawUrl: String) {
        val cleaned = rawUrl.trim()
        if (!OriginalImageDownloader.isHttpImageUrl(cleaned)) {
            urlDownloadError = "请输入有效的 http:// 或 https:// 图片直链"
            return
        }
        scope.launch {
            urlDownloadLoading = true
            urlDownloadError = null
            val res = OriginalImageDownloader.downloadImageUrlToPrepared(context, cleaned)
            urlDownloadLoading = false
            res.fold(
                onSuccess = { prepared ->
                    showUrlInputDialog = false
                    urlInputDraft = ""
                    urlDownloadError = null
                    onImageUrlImported(prepared)
                },
                onFailure = { err ->
                    urlDownloadError = err.message ?: "下载图片链接失败"
                },
            )
        }
    }

    fun triggerToggleFavoriteArtist(artist: String, platform: String, url: String) {
        val clean = artist.trim()
        if (clean.isEmpty()) return
        scope.launch {
            val nowFav = app.historyRepository.toggleFavoriteArtist(
                artistName = clean,
                platform = platform,
                profileUrl = url,
            )
            snackbarHostState.showSnackbar(
                if (nowFav) "已收藏画师：$clean" else "已取消收藏画师：$clean",
            )
        }
    }

    fun bookmarkCurrentTrace() {
        val img = currentImage ?: return
        val activeUrl = activeSite?.let { tabStates[it.id]?.currentUrl }.orEmpty()
        val parsedActiveNav = if (activeUrl.isNotBlank()) {
            WebResultExtractor.parseSourceLink(activeUrl)?.takeIf { it.isArtworkPage }
        } else {
            null
        }
        val webCand = bestWebCandidateByImageId[img.id]
        val clue = effectiveClue
        val topRelay = relayResult?.results
            ?.flatMap { eng -> eng.items.map { eng.engine to it } }
            ?.firstOrNull()
        val resolvedUrl = parsedActiveNav?.canonicalUrl
            ?: webCand?.sourceUrl?.takeIf { it.isNotBlank() }
            ?: activeUrl.ifBlank {
                clue?.primaryUrl.orEmpty().ifBlank {
                    topRelay?.second?.let { it.urls.firstOrNull().orEmpty().ifBlank { it.sourceUrl } }.orEmpty()
                }
            }
        val resolvedArtist = clue?.artist.orEmpty().ifBlank {
            webCand?.artist.orEmpty().ifBlank {
                parsedActiveNav?.artistHint.orEmpty().ifBlank { topRelay?.second?.author.orEmpty() }
            }
        }
        val resolvedPlatform = parsedActiveNav?.platform
            ?: webCand?.platform?.takeIf { it.isNotBlank() }
            ?: clue?.platform.orEmpty().ifBlank {
                activeSite?.name.orEmpty().ifBlank { topRelay?.first.orEmpty() }
            }
        val resolvedTitle = clue?.title.orEmpty().ifBlank {
            webCand?.title.orEmpty().ifBlank {
                topRelay?.second?.title.orEmpty().ifBlank {
                    parsedActiveNav?.let {
                        if (it.pid.isNotBlank()) "${it.platform} #${it.pid}" else ""
                    }.orEmpty().ifBlank { img.displayName }
                }
            }
        }
        scope.launch {
            val resolvedPid = clue?.pid.orEmpty().ifBlank { webCand?.pid.orEmpty() }
                .ifBlank { parsedActiveNav?.pid.orEmpty() }
            val resolvedAuthorId = clue?.authorId.orEmpty().ifBlank { webCand?.authorId.orEmpty() }
                .ifBlank { parsedActiveNav?.authorIdHint.orEmpty() }
            app.historyRepository.recordTrace(
                displayName = img.displayName,
                imageFile = img.webSearchFile,
                artist = resolvedArtist,
                platform = resolvedPlatform,
                sourceUrl = resolvedUrl,
                title = resolvedTitle,
                sourceMethod = "bookmark",
                similarity = webCand?.similarity ?: 0,
                starred = true,
                stableSeed = "${img.displayName}_${img.originalFile.length()}",
                pid = resolvedPid,
                authorId = resolvedAuthorId,
                originalSourceUrl = clue?.originalSourceUrl.orEmpty().ifBlank { webCand?.originalSourceUrl.orEmpty() },
                originalPlatform = clue?.originalPlatform.orEmpty().ifBlank { webCand?.originalPlatform.orEmpty() },
            )
            snackbarHostState.showSnackbar("已加星保存到本地溯源记录")
        }
    }

    fun openUrlWithAppPrefs(targetUrl: String) {
        val prefs = latestAppLaunchPrefs
        openExternalUrl(
            context = context,
            url = targetUrl,
            preferNativeApp = prefs.preferNativeApp,
            preferredPixivPackage = prefs.preferredPixivPackage,
        )
    }

    fun copyToClipboardWithNotice(label: String, value: String) {
        val clipboard = context.getSystemService(ClipboardManager::class.java)
        clipboard?.setPrimaryClip(ClipData.newPlainText(label, value))
        scope.launch {
            snackbarHostState.showSnackbar("已复制$label：$value")
        }
    }

    fun runRelaySearch() {
        val img = currentImage ?: return
        scope.launch {
            relayLoading = true
            relayError = null
            try {
                val resp = app.serverClient.runProxyRelaySearch(
                    settings = serverSettings,
                    imageFile = img.aiUploadFile,
                    onNewHostKeyDiscovered = { app.settingsRepository.updateTrustedHostKey(it) },
                )
                relayResult = resp.data
                onAddSessionTraffic(resp.trafficBytes)
                app.settingsRepository.addTrafficBytes(resp.trafficBytes)
                val firstHit = resp.data.results
                    .filter { it.ok && it.items.isNotEmpty() }
                    .flatMap { eng -> eng.items.map { eng.engine to it } }
                    .firstOrNull()
                if (firstHit != null) {
                    val (engName, item) = firstHit
                    val url = item.urls.firstOrNull().orEmpty().ifBlank { item.sourceUrl }
                    val parsedUrl = WebResultExtractor.parseSourceLink(url)
                    val relayAuthorId = item.urls.firstNotNullOfOrNull { u ->
                        WebResultExtractor.extractAuthorIdFromUrl(u).takeIf { it.isNotBlank() }
                    }.orEmpty().ifBlank { parsedUrl?.authorIdHint.orEmpty() }
                    app.historyRepository.recordTrace(
                        displayName = img.displayName,
                        imageFile = img.webSearchFile,
                        artist = item.author,
                        platform = engName,
                        sourceUrl = url,
                        title = item.title,
                        sourceMethod = "relay",
                        similarity = (item.similarity ?: 0.0).roundToInt(),
                        stableSeed = "${img.displayName}_${img.originalFile.length()}",
                        pid = parsedUrl?.pid.orEmpty(),
                        authorId = relayAuthorId,
                    )
                }
            } catch (e: Exception) {
                relayError = e.message ?: "中转请求失败"
            } finally {
                relayLoading = false
            }
        }
    }

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        snackbarHost = { SnackbarHost(snackbarHostState) },
        topBar = {
            Surface(
                color = MaterialTheme.colorScheme.surface,
                tonalElevation = 2.dp,
            ) {
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .statusBarsPadding(),
                ) {
                    // Adaptive Top App Bar (large-font safe, single-line labels, never clips right buttons)
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 8.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                    ) {
                        if (currentImage != null) {
                            OutlinedButton(
                                onClick = onExitSearchToHome,
                                contentPadding = PaddingValues(horizontal = 7.dp, vertical = 4.dp),
                                modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.ArrowBack,
                                    contentDescription = "返回首页",
                                    modifier = Modifier.size(15.dp),
                                )
                                Spacer(Modifier.width(2.dp))
                                Text(
                                    text = "返回",
                                    maxLines = 1,
                                    softWrap = false,
                                    style = MaterialTheme.typography.labelMedium,
                                )
                            }

                            AsyncImage(
                                model = currentImage.webSearchFile,
                                contentDescription = "当前搜索图片",
                                contentScale = ContentScale.Crop,
                                modifier = Modifier
                                    .size(34.dp)
                                    .clip(RoundedCornerShape(8.dp))
                                    .border(
                                        1.dp,
                                        MaterialTheme.colorScheme.outlineVariant,
                                        RoundedCornerShape(8.dp),
                                    )
                                    .clickable { showCropDialog = true },
                            )

                            FilledTonalButton(
                                onClick = onPickImageFromGallery,
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                            ) {
                                Text(
                                    text = "换图",
                                    maxLines = 1,
                                    softWrap = false,
                                    style = MaterialTheme.typography.labelMedium,
                                )
                            }

                            OutlinedButton(
                                onClick = { showCropDialog = true },
                                contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                                modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                            ) {
                                Text(
                                    text = "裁剪",
                                    maxLines = 1,
                                    softWrap = false,
                                    style = MaterialTheme.typography.labelMedium,
                                )
                            }

                            IconButton(
                                onClick = {
                                    if (shouldPauseWebSearch && currentImage != null) {
                                        enrichedCluesByImageId = enrichedCluesByImageId - currentImage.id
                                        enrichTriggerNonce++
                                    } else if (currentImage != null) {
                                        val targetSiteId = activeSite?.id ?: enabledSites.firstOrNull()?.id
                                        if (targetSiteId != null) {
                                            scope.launch {
                                                webViewPool.reloadSite(targetSiteId, fallbackImage = currentImage)
                                            }
                                        }
                                    }
                                },
                                modifier = Modifier.size(32.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Refresh,
                                    contentDescription = "刷新当前页",
                                    modifier = Modifier.size(17.dp),
                                )
                            }
                        } else {
                            Box(
                                modifier = Modifier
                                    .size(34.dp)
                                    .clip(RoundedCornerShape(10.dp))
                                    .background(
                                        Brush.linearGradient(
                                            colors = listOf(
                                                Color(0xFF4F62D4),
                                                Color(0xFFA84664),
                                            ),
                                        ),
                                    ),
                                contentAlignment = Alignment.Center,
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Search,
                                    contentDescription = null,
                                    tint = Color.White,
                                    modifier = Modifier.size(18.dp),
                                )
                            }
                            Text(
                                text = "ACG 溯源",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }

                        Spacer(modifier = Modifier.weight(1f))

                        if (currentImage != null) {
                            IconButton(
                                onClick = { bookmarkCurrentTrace() },
                                modifier = Modifier.size(38.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.StarOutline,
                                    contentDescription = "加星收藏当前记录",
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                            IconButton(
                                onClick = { showHistorySheet = true },
                                modifier = Modifier.size(38.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.History,
                                    contentDescription = "溯源历史与画师收藏",
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                            IconButton(
                                onClick = { showSiteManager = true },
                                modifier = Modifier.size(38.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Globe,
                                    contentDescription = "网站管理",
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                            IconButton(
                                onClick = { showServerSettings = true },
                                modifier = Modifier.size(38.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Settings,
                                    contentDescription = "服务器设置",
                                    modifier = Modifier.size(19.dp),
                                )
                            }
                        } else {
                            IconButton(
                                onClick = {
                                    onSelectThemeMode(AppThemeMode.nextQuickToggleMode(themeMode, isDarkTheme))
                                },
                                modifier = Modifier.size(40.dp),
                            ) {
                                Icon(
                                    imageVector = if (isDarkTheme) TracerIcons.Sun else TracerIcons.Moon,
                                    contentDescription = if (isDarkTheme) "切换日间模式" else "切换夜间模式",
                                    modifier = Modifier.size(20.dp),
                                )
                            }
                            IconButton(
                                onClick = { showHistorySheet = true },
                                modifier = Modifier.size(40.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.History,
                                    contentDescription = "溯源历史与画师收藏",
                                    modifier = Modifier.size(20.dp),
                                )
                            }
                            TextButton(
                                onClick = { showSiteManager = true },
                                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp),
                                modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Globe,
                                    contentDescription = null,
                                    modifier = Modifier.size(16.dp),
                                )
                                Spacer(Modifier.width(4.dp))
                                Text(
                                    text = "网站",
                                    maxLines = 1,
                                    softWrap = false,
                                    style = MaterialTheme.typography.labelLarge,
                                )
                            }
                            TextButton(
                                onClick = { showServerSettings = true },
                                contentPadding = PaddingValues(horizontal = 6.dp, vertical = 4.dp),
                                modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.Settings,
                                    contentDescription = null,
                                    modifier = Modifier.size(16.dp),
                                )
                                Spacer(Modifier.width(4.dp))
                                Text(
                                    text = "设置",
                                    maxLines = 1,
                                    softWrap = false,
                                    style = MaterialTheme.typography.labelLarge,
                                )
                            }
                        }
                    }

                    // "Back to the organiser" strip. Shown only while a PhotoSweep share is the
                    // current image, and deliberately a slim muted row instead of another top-bar
                    // button: the toolbar is already at its width limit on a narrow phone, and
                    // this is a convenience, not the primary action.
                    if (sourceAppPackage == SourceAppContract.PHOTOSWEEP_PACKAGE && currentImage != null) {
                        SourceAppReturnBanner(onClick = onReturnToSourceApp)
                    }

                    // Multi-image selector strip
                    if (sharedImages.size > 1) {
                        LazyRow(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 12.dp, vertical = 4.dp),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            itemsIndexed(sharedImages) { idx, item ->
                                val selected = idx == selectedImageIndex
                                AsyncImage(
                                    model = item.webSearchFile,
                                    contentDescription = null,
                                    contentScale = ContentScale.Crop,
                                    modifier = Modifier
                                        .size(38.dp)
                                        .clip(RoundedCornerShape(8.dp))
                                        .border(
                                            width = if (selected) 2.5.dp else 1.dp,
                                            color = if (selected) {
                                                MaterialTheme.colorScheme.primary
                                            } else {
                                                MaterialTheme.colorScheme.outlineVariant
                                            },
                                            shape = RoundedCornerShape(8.dp),
                                        )
                                        .clickable { onSelectImageIndex(idx) },
                                )
                            }
                        }
                    }

                    // Persistent High-Contrast Warning Banner whenever serverRelayEnabled == true
                    if (serverRelayEnabled) {
                        Surface(
                            color = Color(0xFFB71C1C),
                            contentColor = Color.White,
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Row(
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .padding(horizontal = 12.dp, vertical = 8.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.ShieldAlert,
                                    contentDescription = null,
                                    tint = Color(0xFFFFCA28),
                                    modifier = Modifier.size(20.dp),
                                )
                                Column(modifier = Modifier.weight(1f)) {
                                    Text(
                                        text = "服务器中转已开启 · 耗流 ${formatTrafficSize(sessionTrafficBytes)}",
                                        style = MaterialTheme.typography.labelMedium,
                                        fontWeight = FontWeight.Bold,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                    Text(
                                        text = "正在使用服务端中转流量（检测到本地代理会自动关闭）",
                                        style = MaterialTheme.typography.labelSmall,
                                        color = Color(0xFFFFCDD2),
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                }
                                if (currentImage != null) {
                                    Button(
                                        onClick = {
                                            showRelayResultsSheet = true
                                            if (relayResult == null && !relayLoading) {
                                                runRelaySearch()
                                            }
                                        },
                                        colors = ButtonDefaults.buttonColors(
                                            containerColor = Color(0xFFFFCA28),
                                            contentColor = Color.Black,
                                        ),
                                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                        modifier = Modifier.heightIn(min = 32.dp),
                                    ) {
                                        Text(
                                            text = "中转查",
                                            maxLines = 1,
                                            softWrap = false,
                                            style = MaterialTheme.typography.labelSmall,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                                OutlinedButton(
                                    onClick = { triggerRelayToggle(false) },
                                    border = BorderStroke(1.dp, Color.White.copy(alpha = 0.7f)),
                                    colors = ButtonDefaults.outlinedButtonColors(contentColor = Color.White),
                                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 4.dp),
                                    modifier = Modifier.heightIn(min = 32.dp),
                                ) {
                                    Text(
                                        text = "关闭",
                                        maxLines = 1,
                                        softWrap = false,
                                        style = MaterialTheme.typography.labelSmall,
                                    )
                                }
                            }
                        }
                    }

                    // Parallel WebView Status Tab Row
                    if (enabledSites.isNotEmpty() && currentImage != null && !shouldPauseWebSearch) {
                        PrimaryScrollableTabRow(
                            selectedTabIndex = safeTabIndex,
                            edgePadding = 8.dp,
                        ) {
                            enabledSites.forEachIndexed { idx, site ->
                                val st = tabStates[site.id]
                                val dotColor = when (st?.status) {
                                    SiteLoadStatus.LOADING, SiteLoadStatus.SEARCHING -> Color(0xFFFFA000)
                                    SiteLoadStatus.DONE -> Color(0xFF2E7D32)
                                    SiteLoadStatus.NEED_ACTION -> Color(0xFF1976D2)
                                    SiteLoadStatus.ERROR -> Color(0xFFC62828)
                                    else -> MaterialTheme.colorScheme.outlineVariant
                                }
                                Tab(
                                    selected = idx == safeTabIndex,
                                    onClick = { activeTabIndex = idx },
                                    text = {
                                        Row(
                                            verticalAlignment = Alignment.CenterVertically,
                                            horizontalArrangement = Arrangement.spacedBy(5.dp),
                                        ) {
                                            Box(
                                                modifier = Modifier
                                                    .size(7.dp)
                                                    .clip(CircleShape)
                                                    .background(dotColor),
                                            )
                                            Text(
                                                text = site.name,
                                                maxLines = 1,
                                                softWrap = false,
                                                overflow = TextOverflow.Ellipsis,
                                            )
                                        }
                                    },
                                )
                            }
                        }
                        val activeTabState = activeSite?.let { tabStates[it.id] }
                        if (activeTabState != null &&
                            (activeTabState.status == SiteLoadStatus.LOADING ||
                                activeTabState.status == SiteLoadStatus.SEARCHING) &&
                            activeTabState.progress in 1..99
                        ) {
                            LinearProgressIndicator(
                                progress = { (activeTabState.progress / 100f).coerceIn(0f, 1f) },
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .height(2.dp),
                            )
                        }
                    }
                }
            }
        },
        floatingActionButton = {
            if (currentImage != null) {
                ExtendedFloatingActionButton(
                    onClick = { showAiSheet = true },
                    containerColor = MaterialTheme.colorScheme.primary,
                    contentColor = MaterialTheme.colorScheme.onPrimary,
                    icon = {
                        Icon(
                            imageVector = TracerIcons.Sparkles,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                    },
                    text = {
                        Text(
                            text = "AI 溯源",
                            maxLines = 1,
                            softWrap = false,
                            fontWeight = FontWeight.SemiBold,
                        )
                    },
                )
            }
        },
    ) { innerPadding ->
        Box(
            modifier = Modifier
                .fillMaxSize()
                .padding(innerPadding),
        ) {
            if (currentImage == null) {
                EmptyStartView(
                    enabledSites = enabledSites,
                    proxyVpnDetail = proxyVpnStatus.detail,
                    isProxyActive = proxyVpnStatus.isAnyProxyOrVpnActive,
                    serverSettings = serverSettings,
                    sauceNaoKeyConfigured = sauceNaoPrefs.isConfigured,
                    historyCount = historyEntries.size,
                    onPickImage = onPickImageFromGallery,
                    onPasteImageUrl = {
                        val clipUrl = readClipboardUrl()
                        urlInputDraft = clipUrl
                        urlDownloadError = null
                        showUrlInputDialog = true
                        if (clipUrl.isNotBlank()) {
                            triggerImportImageUrl(clipUrl)
                        }
                    },
                    onOpenHistory = { showHistorySheet = true },
                    onOpenSites = { showSiteManager = true },
                    onOpenServerSettings = { showServerSettings = true },
                    onOpenSauceNaoApiPage = {
                        openExternalUrl(
                            context = context,
                            url = SauceNaoKeySupport.API_PAGE_URL,
                            preferNativeApp = false,
                        )
                    },
                )
            } else if (shouldPauseWebSearch) {
                val activeClueForCard = effectiveClue ?: currentImage.filenameClue
                val artistFav = activeClueForCard.artist.isNotBlank() &&
                    TraceHistoryLogic.normalizeArtistKey(activeClueForCard.artist) in favoriteArtistKeys
                FilenameMatchPrimaryView(
                    image = currentImage,
                    clue = activeClueForCard,
                    isEnriching = enrichingImageId == currentImage.id,
                    enabledSiteCount = enabledSites.size,
                    onContinueWebSearch = {
                        webSearchBypassedImageIds = webSearchBypassedImageIds + currentImage.id
                    },
                    onOpenCrop = { showCropDialog = true },
                    onOpenUrl = { url -> openUrlWithAppPrefs(url) },
                    onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
                    onDownloadOriginal = { url, artist -> triggerDownloadOriginal(url, artist) },
                    onFavoriteArtist = { artist, platform, url ->
                        triggerToggleFavoriteArtist(artist, platform, url)
                    },
                    isArtistFavorited = artistFav,
                    followTarget = activeFollowTarget,
                    followState = resolveFollowUiState(activeFollowTarget),
                    onFollowAction = { t -> triggerFollowMutation(t, true) },
                    onUnfollowRequest = { t -> pendingUnfollowTarget = t },
                    onOpenSocialLogin = { p -> activeSocialLoginPlatform = p },
                    onRetryOrWebFollow = { t ->
                        if (t.platform == SocialPlatform.X &&
                            resolveFollowUiState(t).state == FollowCheckState.NEED_INTERACTION
                        ) {
                            activeInAppXTarget = t
                        } else {
                            triggerCheckFollow(t, forceRefresh = true)
                        }
                    },
                )
            } else {
                Column(modifier = Modifier.fillMaxSize()) {
                    val activeClue = effectiveClue
                    val liveWebCand = bestWebCandidateByImageId[currentImage.id]
                    if (liveWebCand != null && (preferWebOverFilenameBanner || activeClue?.matched != true)) {
                        WebResultCompactBanner(
                            candidate = liveWebCand,
                            isEnriching = enrichingWebImageId == currentImage.id,
                            isArtistFavorited = liveWebCand.artist.isNotBlank() &&
                                TraceHistoryLogic.normalizeArtistKey(liveWebCand.artist) in favoriteArtistKeys,
                            onOpenSource = { url -> openUrlWithAppPrefs(url) },
                            onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
                            onDownloadOriginal = { url, artist -> triggerDownloadOriginal(url, artist) },
                            onFavoriteArtist = { artist, platform, url ->
                                triggerToggleFavoriteArtist(artist, platform, url)
                            },
                            followTarget = activeFollowTarget,
                            followState = resolveFollowUiState(activeFollowTarget),
                            onFollowAction = { t -> triggerFollowMutation(t, true) },
                            onUnfollowRequest = { t -> pendingUnfollowTarget = t },
                            onOpenSocialLogin = { p -> activeSocialLoginPlatform = p },
                            onRetryOrWebFollow = { t ->
                                if (t.platform == SocialPlatform.X &&
                                    resolveFollowUiState(t).state == FollowCheckState.NEED_INTERACTION
                                ) {
                                    activeInAppXTarget = t
                                } else {
                                    triggerCheckFollow(t, forceRefresh = true)
                                }
                            },
                        )
                    } else if (activeClue != null && activeClue.matched) {
                        val canReturnToCard = currentImage.filenameClue.highConfidence &&
                            filenameMatchPrefs.skipWebSearchOnMatch &&
                            currentImage.id in webSearchBypassedImageIds
                        FilenameMatchCompactBanner(
                            clue = activeClue,
                            isEnriching = enrichingImageId == currentImage.id,
                            canReturnToMatchCard = canReturnToCard,
                            onReturnToMatchCard = {
                                webSearchBypassedImageIds = webSearchBypassedImageIds - currentImage.id
                            },
                            onOpenUrl = { url -> openUrlWithAppPrefs(url) },
                            onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
                            followTarget = activeFollowTarget,
                            followState = resolveFollowUiState(activeFollowTarget),
                            onFollowAction = { t -> triggerFollowMutation(t, true) },
                            onUnfollowRequest = { t -> pendingUnfollowTarget = t },
                            onOpenSocialLogin = { p -> activeSocialLoginPlatform = p },
                            onRetryOrWebFollow = { t ->
                                if (t.platform == SocialPlatform.X &&
                                    resolveFollowUiState(t).state == FollowCheckState.NEED_INTERACTION
                                ) {
                                    activeInAppXTarget = t
                                } else {
                                    triggerCheckFollow(t, forceRefresh = true)
                                }
                            },
                        )
                    } else {
                        if (liveWebCand != null) {
                            WebResultCompactBanner(
                                candidate = liveWebCand,
                                isEnriching = enrichingWebImageId == currentImage.id,
                                isArtistFavorited = liveWebCand.artist.isNotBlank() &&
                                    TraceHistoryLogic.normalizeArtistKey(liveWebCand.artist) in favoriteArtistKeys,
                                onOpenSource = { url -> openUrlWithAppPrefs(url) },
                                onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
                                onDownloadOriginal = { url, artist -> triggerDownloadOriginal(url, artist) },
                                onFavoriteArtist = { artist, platform, url ->
                                    triggerToggleFavoriteArtist(artist, platform, url)
                                },
                                followTarget = activeFollowTarget,
                                followState = resolveFollowUiState(activeFollowTarget),
                                onFollowAction = { t -> triggerFollowMutation(t, true) },
                                onUnfollowRequest = { t -> pendingUnfollowTarget = t },
                                onOpenSocialLogin = { p -> activeSocialLoginPlatform = p },
                                onRetryOrWebFollow = { t ->
                                    if (t.platform == SocialPlatform.X &&
                                        resolveFollowUiState(t).state == FollowCheckState.NEED_INTERACTION
                                    ) {
                                        activeInAppXTarget = t
                                    } else {
                                        triggerCheckFollow(t, forceRefresh = true)
                                    }
                                },
                            )
                        }
                    }
                    Box(
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxWidth(),
                    ) {
                        AndroidView(
                            factory = {
                                (webViewPool.container.parent as? ViewGroup)?.removeView(webViewPool.container)
                                webViewPool.onContainerAttached()
                                webViewPool.container
                            },
                            modifier = Modifier.fillMaxSize(),
                        )

                        val activeRuntime = activeSite?.let { tabStates[it.id] }
                        if (activeRuntime != null && activeRuntime.status != SiteLoadStatus.DONE) {
                            val hint = activeRuntime.message
                            if (hint.isNotBlank()) {
                                Surface(
                                    shape = RoundedCornerShape(12.dp),
                                    color = MaterialTheme.colorScheme.surfaceContainerHigh.copy(alpha = 0.95f),
                                    shadowElevation = 4.dp,
                                    modifier = Modifier
                                        .align(Alignment.BottomStart)
                                        .padding(start = 12.dp, bottom = 16.dp, end = 148.dp),
                                ) {
                                    Row(
                                        modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                                    ) {
                                        if (
                                            activeRuntime.status == SiteLoadStatus.LOADING ||
                                            activeRuntime.status == SiteLoadStatus.SEARCHING
                                        ) {
                                            CircularProgressIndicator(
                                                modifier = Modifier.size(14.dp),
                                                strokeWidth = 2.dp,
                                            )
                                        }
                                        Text(
                                            text = hint,
                                            style = MaterialTheme.typography.labelSmall,
                                            maxLines = 2,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f, fill = false),
                                        )
                                        if (activeRuntime.status == SiteLoadStatus.ERROR && !serverRelayEnabled) {
                                            TextButton(
                                                onClick = {
                                                    triggerRelayToggle(true)
                                                    showRelayResultsSheet = true
                                                },
                                                contentPadding = PaddingValues(horizontal = 4.dp),
                                            ) {
                                                Text(
                                                    text = "开中转",
                                                    maxLines = 1,
                                                    softWrap = false,
                                                    style = MaterialTheme.typography.labelSmall,
                                                )
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showCropDialog && currentImage != null) {
        ImageCropDialog(
            image = currentImage,
            onDismiss = { showCropDialog = false },
            onConfirmCrop = { rect ->
                showCropDialog = false
                if (!rect.isFullImage) {
                    webSearchBypassedImageIds = webSearchBypassedImageIds + currentImage.id
                }
                scope.launch {
                    val updated = ShareImageIngestor.applyCrop(context, currentImage, rect)
                    onUpdateCurrentImage(updated)
                }
            },
        )
    }

    if (showSiteManager) {
        SiteManagerSheet(
            sites = sites,
            onDismiss = { showSiteManager = false },
            onSaveSites = { next -> scope.launch { app.settingsRepository.saveSearchSites(next) } },
            onResetBuiltIns = { scope.launch { app.settingsRepository.resetBuiltInSites() } },
        )
    }

    if (showServerSettings) {
        ServerSettingsSheet(
            serverSettings = serverSettings,
            filenameMatchSettings = filenameMatchPrefs,
            appLaunchSettings = appLaunchPrefs,
            socialAccountSettings = socialAccountPrefs,
            sauceNaoSettings = sauceNaoPrefs,
            themeMode = themeMode,
            onSelectThemeMode = onSelectThemeMode,
            pixivVerifyLoading = pixivVerifyLoading,
            pixivVerifyMessage = pixivVerifyMessage,
            relayEnabled = serverRelayEnabled,
            autoDisableOnVpn = relayPrefs.autoDisableOnVpn,
            autoDisableOnBackground = relayPrefs.autoDisableOnBackground,
            sessionTrafficBytes = sessionTrafficBytes,
            totalTrafficBytes = relayPrefs.totalTrafficBytes,
            proxyVpnStatus = proxyVpnStatus,
            healthCheckLoading = healthLoading,
            healthCheckMessage = healthMessage,
            onDismiss = { showServerSettings = false },
            onSaveServerSettings = { next ->
                scope.launch { app.settingsRepository.saveServerSettings(next) }
            },
            onSaveFilenameMatchSettings = { skipWeb, enrichOnline ->
                scope.launch {
                    app.settingsRepository.saveFilenameMatchSettings(skipWeb, enrichOnline)
                }
            },
            onSaveAppLaunchSettings = { preferNative, preferredPkg ->
                scope.launch {
                    app.settingsRepository.saveAppLaunchSettings(preferNative, preferredPkg)
                }
            },
            onSaveSauceNaoSettings = { next ->
                scope.launch { app.settingsRepository.saveSauceNaoSettings(next) }
            },
            onOpenSocialLogin = { plat -> activeSocialLoginPlatform = plat },
            onVerifyAndSavePixivCookie = { cookieStr -> verifyAndSavePixivSession(cookieStr) },
            onDisconnectSocial = { plat -> disconnectSocialAccount(plat) },
            onToggleAutoCheckFollow = { enabled ->
                scope.launch {
                    app.settingsRepository.saveSocialAccountSettings(
                        latestSocialPrefs.copy(autoCheckFollowStatus = enabled),
                    )
                }
            },
            onToggleRelay = { enable -> triggerRelayToggle(enable) },
            onSaveSafetyFlags = { autoVpn, autoBg ->
                scope.launch { app.settingsRepository.saveRelaySafetyFlags(autoVpn, autoBg) }
            },
            onResetSessionTraffic = onResetSessionTraffic,
            onTestConnection = { testSettings ->
                scope.launch {
                    healthLoading = true
                    healthMessage = null
                    try {
                        val resp = app.serverClient.checkHealth(
                            settings = testSettings,
                            onNewHostKeyDiscovered = { app.settingsRepository.updateTrustedHostKey(it) },
                        )
                        val h = resp.data
                        healthMessage = if (h.upstream.aistudioReachable) {
                            "✅ 连接成功！AIStudio2API 在线（可用模型 ${h.upstream.modelsCount} 个，快筛=${h.flashModel}，深搜=${h.proModel}）"
                        } else {
                            "⚠️ 溯源服务可达，但 AIStudio2API(127.0.0.1:2048) 不可达：${h.upstream.error}"
                        }
                    } catch (e: Exception) {
                        healthMessage = "❌ 连接失败：${e.message}"
                    } finally {
                        healthLoading = false
                    }
                }
            },
        )
    }

    if (showAiSheet && currentImage != null) {
        AiAssistBottomSheet(
            connectionMode = serverSettings.connectionMode,
            tunnelStatus = tunnelStatus,
            aiTrafficBytes = sessionTrafficBytes,
            stage1Loading = aiStage1Loading,
            stage1Result = aiStage1Result,
            stage1Error = aiStage1Error,
            stage2Loading = aiStage2Loading,
            stage2Result = aiStage2Result,
            stage2Error = aiStage2Error,
            onDismiss = { showAiSheet = false },
            onRunStage1 = { force ->
                scope.launch {
                    aiStage1Loading = true
                    aiStage1Error = null
                    try {
                        val resp = app.serverClient.runFastTriage(
                            settings = serverSettings,
                            imageFile = currentImage.aiUploadFile,
                            forceRefresh = force,
                            onNewHostKeyDiscovered = { app.settingsRepository.updateTrustedHostKey(it) },
                        )
                        aiStage1Result = resp.data
                        onAddSessionTraffic(resp.trafficBytes)
                        app.settingsRepository.addTrafficBytes(resp.trafficBytes)
                        val firstBooru = resp.data.booruMatches.firstOrNull()
                        val firstAnime = resp.data.animeMatches.firstOrNull()
                        val firstChar = resp.data.characters.firstOrNull()
                        if (firstBooru != null || firstAnime != null || firstChar != null) {
                            val booruSrcUrl = firstBooru?.sourceUrl.orEmpty().ifBlank { firstBooru?.postUrl.orEmpty() }
                            val stage1Url = booruSrcUrl.ifBlank { firstAnime?.sourceUrl.orEmpty() }
                            val parsedStage1 = WebResultExtractor.parseSourceLink(stage1Url)
                            val stage1OrigUrl = firstBooru?.sourceUrl.orEmpty()
                                .takeIf {
                                    it.isNotBlank() &&
                                        firstBooru?.postUrl?.isNotBlank() == true &&
                                        it != firstBooru.postUrl
                                }.orEmpty()
                            val parsedOrig = WebResultExtractor.parseSourceLink(stage1OrigUrl)
                            app.historyRepository.recordTrace(
                                displayName = currentImage.displayName,
                                imageFile = currentImage.webSearchFile,
                                artist = firstBooru?.artist.orEmpty().ifBlank {
                                    resp.data.ocrClues.artistSignatures.firstOrNull().orEmpty()
                                },
                                platform = firstBooru?.engine.orEmpty().ifBlank { firstAnime?.engine.orEmpty() },
                                sourceUrl = firstBooru?.postUrl.orEmpty().ifBlank { stage1Url },
                                title = firstAnime?.title.orEmpty().ifBlank {
                                    firstChar?.let { "${it.nameZh.ifBlank { it.nameJa }} (${it.workTitle})" }
                                        .orEmpty()
                                },
                                sourceMethod = "ai_stage1",
                                similarity = firstAnime?.similarity?.roundToInt() ?: 0,
                                stableSeed = "${currentImage.displayName}_${currentImage.originalFile.length()}",
                                pid = parsedOrig?.pid.orEmpty().ifBlank { parsedStage1?.pid.orEmpty() },
                                authorId = parsedOrig?.authorIdHint.orEmpty().ifBlank { parsedStage1?.authorIdHint.orEmpty() },
                                originalSourceUrl = stage1OrigUrl,
                                originalPlatform = parsedOrig?.platform.orEmpty(),
                            )
                        }
                    } catch (e: Exception) {
                        aiStage1Error = e.message ?: "AI 快筛失败"
                    } finally {
                        aiStage1Loading = false
                    }
                }
            },
            onRunStage2 = { force ->
                scope.launch {
                    aiStage2Loading = true
                    aiStage2Error = null
                    try {
                        val summaryCtx = aiStage1Result?.let { s1 ->
                            "角色: ${s1.characters.joinToString { "${it.nameZh}/${it.nameJa}(${it.workTitle})" }}; " +
                                "OCR签名: ${s1.ocrClues.artistSignatures.joinToString()}; " +
                                "Tags: ${s1.danbooruTags.joinToString()}"
                        }.orEmpty()
                        val resp = app.serverClient.runDeepSearch(
                            settings = serverSettings,
                            imageFile = currentImage.aiUploadFile,
                            stage1Summary = summaryCtx,
                            forceRefresh = force,
                            onNewHostKeyDiscovered = { app.settingsRepository.updateTrustedHostKey(it) },
                        )
                        aiStage2Result = resp.data
                        onAddSessionTraffic(resp.trafficBytes)
                        app.settingsRepository.addTrafficBytes(resp.trafficBytes)
                        val firstVerified = resp.data.verifiedSources.firstOrNull()
                        if (firstVerified != null) {
                            app.historyRepository.recordTrace(
                                displayName = currentImage.displayName,
                                imageFile = currentImage.webSearchFile,
                                platform = "AI深搜",
                                sourceUrl = firstVerified.url,
                                title = firstVerified.title,
                                sourceMethod = "ai_stage2",
                                stableSeed = "${currentImage.displayName}_${currentImage.originalFile.length()}",
                            )
                        }
                    } catch (e: Exception) {
                        aiStage2Error = e.message ?: "Pro 联网深搜失败"
                    } finally {
                        aiStage2Loading = false
                    }
                }
            },
            onSearchKeywordInWebView = { query ->
                val wasPaused = shouldPauseWebSearch
                webSearchBypassedImageIds = webSearchBypassedImageIds + currentImage.id
                val targetSite = enabledSites.firstOrNull { it.id == "google_lens" }
                    ?: enabledSites.firstOrNull { it.id == "yandex" }
                    ?: activeSite
                if (targetSite != null) {
                    val idx = enabledSites.indexOfFirst { it.id == targetSite.id }
                    if (idx >= 0) activeTabIndex = idx
                    val url = WebViewUploadScripts.buildKeywordRedirectUrl(targetSite, query)
                    if (wasPaused) {
                        pendingKeywordSearch = targetSite.id to url
                    } else {
                        webViewPool.openUrlInActiveOrSite(targetSite.id, url)
                    }
                    showAiSheet = false
                }
            },
            onOpenSettings = {
                showAiSheet = false
                showServerSettings = true
            },
            onOpenUrl = { url -> openUrlWithAppPrefs(url) },
        )
    }

    if (showRelayResultsSheet && currentImage != null) {
        RelayResultsSheet(
            loading = relayLoading,
            response = relayResult,
            error = relayError,
            sessionTrafficBytes = sessionTrafficBytes,
            onDismiss = { showRelayResultsSheet = false },
            onRunRelaySearch = { runRelaySearch() },
            onDisableRelay = { triggerRelayToggle(false) },
            onOpenUrl = { url -> openUrlWithAppPrefs(url) },
            onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
            onDownloadOriginal = { url, artist -> triggerDownloadOriginal(url, artist) },
            onFavoriteArtist = { artist, platform, url ->
                triggerToggleFavoriteArtist(artist, platform, url)
            },
            favoriteArtistKeys = favoriteArtistKeys,
        )
    }

    HistoryFavoritesSheet(
        visible = showHistorySheet,
        historyEntries = historyEntries,
        favoriteArtists = favoriteArtists,
        onDismiss = { showHistorySheet = false },
        onToggleHistoryStar = { id -> scope.launch { app.historyRepository.toggleHistoryStar(id) } },
        onDeleteHistory = { id -> scope.launch { app.historyRepository.deleteHistory(id) } },
        onClearUnstarredHistory = {
            scope.launch {
                app.historyRepository.clearUnstarredHistory()
                snackbarHostState.showSnackbar("已清理未星标的历史记录")
            }
        },
        onOpenUrl = { url -> openUrlWithAppPrefs(url) },
        onCopyText = { label, value -> copyToClipboardWithNotice(label, value) },
        onSaveFavoriteArtist = { artist, platform, url ->
            scope.launch {
                app.historyRepository.saveFavoriteArtist(artist, platform, url)
                snackbarHostState.showSnackbar("已收藏画师：$artist")
            }
        },
        onRemoveFavoriteArtist = { id -> scope.launch { app.historyRepository.removeFavoriteArtist(id) } },
        onDownloadOriginal = { url, artist -> triggerDownloadOriginal(url, artist) },
        isPixivLinked = socialAccountPrefs.isPixivLinked,
        isXLinked = socialAccountPrefs.isXLinked || xWebHelper.isXCookiePresent(),
        resolveFollowState = { t -> resolveFollowUiState(t) },
        onCheckFollow = { t -> triggerCheckFollow(t, forceRefresh = true) },
        onFollowAction = { t -> triggerFollowMutation(t, true) },
        onUnfollowRequest = { t -> pendingUnfollowTarget = t },
        onOpenSocialLogin = { plat -> activeSocialLoginPlatform = plat },
        onRetryOrWebFollow = { t ->
            if (t.platform == SocialPlatform.X &&
                resolveFollowUiState(t).state == FollowCheckState.NEED_INTERACTION
            ) {
                activeInAppXTarget = t
            } else {
                triggerCheckFollow(t, forceRefresh = true)
            }
        },
    )

    pendingUnfollowTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { pendingUnfollowTarget = null },
            title = { Text("确认取消关注？", maxLines = 1, overflow = TextOverflow.Ellipsis) },
            text = {
                val name = target.displayName.ifBlank { target.accountId }
                val plat = if (target.platform == SocialPlatform.PIXIV) "Pixiv" else "X"
                Text("确定要在 $plat 取消关注「$name」吗？")
            },
            confirmButton = {
                Button(
                    onClick = {
                        pendingUnfollowTarget = null
                        triggerFollowMutation(target, false)
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = MaterialTheme.colorScheme.error,
                        contentColor = MaterialTheme.colorScheme.onError,
                    ),
                ) {
                    Text("确认取消关注", maxLines = 1, softWrap = false)
                }
            },
            dismissButton = {
                TextButton(onClick = { pendingUnfollowTarget = null }) {
                    Text("保留", maxLines = 1, softWrap = false)
                }
            },
        )
    }

    if (showUrlInputDialog) {
        AlertDialog(
            onDismissRequest = {
                if (!urlDownloadLoading) {
                    showUrlInputDialog = false
                    urlDownloadError = null
                }
            },
            title = { Text("粘贴图片链接搜图") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(
                        text = "支持 http:// / https:// 图片直链（自动识别 Pixiv/X Referer，最大 30MB，安全校验拦截内网地址）",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    OutlinedTextField(
                        value = urlInputDraft,
                        onValueChange = {
                            urlInputDraft = it
                            urlDownloadError = null
                        },
                        label = { Text("图片 URL") },
                        placeholder = { Text("https://example.com/illust.png") },
                        singleLine = true,
                        enabled = !urlDownloadLoading,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    if (urlDownloadLoading) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                            Text("正在安全拉取图片...", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                    if (!urlDownloadError.isNullOrBlank()) {
                        Text(
                            text = urlDownloadError.orEmpty(),
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }
                }
            },
            confirmButton = {
                Button(
                    onClick = { triggerImportImageUrl(urlInputDraft) },
                    enabled = !urlDownloadLoading && urlInputDraft.isNotBlank(),
                ) {
                    Text(if (urlDownloadLoading) "拉取中..." else "下载并搜图")
                }
            },
            dismissButton = {
                TextButton(
                    onClick = {
                        showUrlInputDialog = false
                        urlDownloadError = null
                    },
                    enabled = !urlDownloadLoading,
                ) {
                    Text("取消")
                }
            },
        )
    }

    activeSocialLoginPlatform?.let { loginPlatform ->
        SocialWebDialog(
            platform = loginPlatform,
            onDismiss = { activeSocialLoginPlatform = null },
            onPixivSessionCaptured = { sid ->
                activeSocialLoginPlatform = null
                verifyAndSavePixivSession(sid)
            },
            onXLoginCaptured = { handle ->
                activeSocialLoginPlatform = null
                scope.launch {
                    val cookieOk = xWebHelper.isXCookiePresent()
                    if (cookieOk) {
                        app.settingsRepository.saveSocialAccountSettings(
                            latestSocialPrefs.copy(
                                xLoggedIn = true,
                                xAccountHandle = handle.ifBlank { latestSocialPrefs.xAccountHandle },
                            ),
                        )
                        followStatesByKey = followStatesByKey.filterKeys { !it.startsWith("x:") }
                        snackbarHostState.showSnackbar(
                            "✅ X 账号已连接" + handle.takeIf { it.isNotBlank() }?.let { " (@$it)" }.orEmpty(),
                        )
                    } else {
                        snackbarHostState.showSnackbar("未检测到 X 登录凭证，请确认已成功登录")
                    }
                }
            },
        )
    }

    activeInAppXTarget?.let { target ->
        SocialWebDialog(
            platform = SocialPlatform.X,
            profileUrl = target.profileUrl,
            profileHandle = target.accountId,
            onDismiss = { activeInAppXTarget = null },
            onProfileProbeOnClose = { handle, probe ->
                val clean = handle.trim().removePrefix("@")
                val mappedState = when (probe.status) {
                    "following" -> FollowUiState(
                        FollowCheckState.FOLLOWING,
                        "已关注 @$clean",
                        clean,
                        probe.displayName,
                    )
                    "not_following" -> FollowUiState(
                        FollowCheckState.NOT_FOLLOWING,
                        "尚未关注 @$clean",
                        clean,
                        probe.displayName,
                    )
                    "login_required" -> FollowUiState(FollowCheckState.NOT_LINKED, "需要登录 X")
                    else -> null
                }
                if (mappedState != null) {
                    xWebHelper.updateCachedState(clean, mappedState)
                    followStatesByKey = followStatesByKey + (target.cacheKey to mappedState)
                }
                activeInAppXTarget = null
            },
        )
    }
}

@Composable
private fun SourceAppReturnBanner(onClick: () -> Unit) {
    Surface(
        color = MaterialTheme.colorScheme.secondaryContainer,
        contentColor = MaterialTheme.colorScheme.onSecondaryContainer,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .clickable(onClick = onClick)
                .padding(horizontal = 12.dp, vertical = 6.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(6.dp),
        ) {
            Icon(
                imageVector = TracerIcons.ArrowBack,
                contentDescription = null,
                modifier = Modifier.size(15.dp),
            )
            Text(
                text = "返回图片整理",
                style = MaterialTheme.typography.labelMedium,
                fontWeight = FontWeight.Medium,
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f),
            )
            Text(
                text = "PhotoSweep",
                style = MaterialTheme.typography.labelSmall,
                color = MaterialTheme.colorScheme.onSecondaryContainer.copy(alpha = 0.7f),
                maxLines = 1,
                softWrap = false,
            )
        }
    }
}

@Composable
private fun WebResultCompactBanner(
    candidate: WebExtractedCandidate,
    isEnriching: Boolean,
    isArtistFavorited: Boolean,
    onOpenSource: (String) -> Unit,
    onCopyText: (label: String, value: String) -> Unit,
    onDownloadOriginal: (sourceUrl: String, artist: String) -> Unit,
    onFavoriteArtist: (artist: String, platform: String, url: String) -> Unit,
    followTarget: FollowTarget? = null,
    followState: FollowUiState = FollowUiState(),
    onFollowAction: ((FollowTarget) -> Unit)? = null,
    onUnfollowRequest: ((FollowTarget) -> Unit)? = null,
    onOpenSocialLogin: ((SocialPlatform) -> Unit)? = null,
    onRetryOrWebFollow: ((FollowTarget) -> Unit)? = null,
) {
    val basePlatform = candidate.platform.ifBlank { candidate.siteName }
    val platformLabel = if (candidate.originalPlatform.isNotBlank() &&
        !candidate.originalPlatform.equals(basePlatform, ignoreCase = true)
    ) {
        "$basePlatform → ${candidate.originalPlatform}"
    } else {
        basePlatform
    }
    val openUrlTarget = candidate.preferredOpenUrl
    val booruUrlTarget = candidate.booruPostUrl
    val headline = buildString {
        append("已记入历史：")
        append(platformLabel)
        if (candidate.pid.isNotBlank()) append(" #${candidate.pid}")
        if (candidate.similarity > 0) append(" (${candidate.similarity}%)")
    }
    val subline = listOfNotNull(
        candidate.artist.takeIf { it.isNotBlank() }?.let { "画师:$it" },
        candidate.title.takeIf { it.isNotBlank() },
    ).joinToString(" · ")
    val hdUrlTarget = listOf(openUrlTarget, candidate.sourceUrl)
        .firstOrNull { it.isNotBlank() && OriginalImageDownloader.parseHdTargetUrl(it) != null }
        .orEmpty()

    Surface(
        color = MaterialTheme.colorScheme.secondaryContainer.copy(alpha = 0.78f),
        tonalElevation = 2.dp,
        modifier = Modifier
            .fillMaxWidth()
            .clickable(enabled = openUrlTarget.isNotBlank()) {
                onOpenSource(openUrlTarget)
            },
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 5.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.History,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.secondary,
                    modifier = Modifier.size(15.dp),
                )
                Column(modifier = Modifier.weight(1f)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(5.dp),
                    ) {
                        Text(
                            text = headline,
                            style = MaterialTheme.typography.labelMedium,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        if (isEnriching) {
                            CircularProgressIndicator(modifier = Modifier.size(11.dp), strokeWidth = 1.6.dp)
                        }
                    }
                    if (subline.isNotBlank()) {
                        Text(
                            text = subline,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (openUrlTarget.isNotBlank()) {
                    val openShortLabel = when {
                        candidate.originalPlatform.isNotBlank() -> "打开${candidate.originalPlatform}"
                        openUrlTarget.contains("pixiv.net", ignoreCase = true) -> "打开Pixiv"
                        openUrlTarget.contains("x.com/", ignoreCase = true) ||
                            openUrlTarget.contains("twitter.com/", ignoreCase = true) -> "打开X"
                        else -> "打开"
                    }
                    TextButton(
                        onClick = { onOpenSource(openUrlTarget) },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                        modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 28.dp),
                    ) {
                        Text(
                            text = openShortLabel,
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
                if (booruUrlTarget.isNotBlank()) {
                    TextButton(
                        onClick = { onOpenSource(booruUrlTarget) },
                        contentPadding = PaddingValues(horizontal = 5.dp, vertical = 2.dp),
                        modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 28.dp),
                    ) {
                        Text(
                            text = "图站",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
                if (hdUrlTarget.isNotBlank()) {
                    TextButton(
                        onClick = { onDownloadOriginal(hdUrlTarget, candidate.artist) },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                        modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 28.dp),
                    ) {
                        Text(
                            text = "存原图",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
                if (candidate.artist.isNotBlank()) {
                    TextButton(
                        onClick = {
                            onFavoriteArtist(
                                candidate.artist,
                                candidate.preferredPlatform,
                                openUrlTarget,
                            )
                        },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                        modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 28.dp),
                    ) {
                        Text(
                            text = if (isArtistFavorited) "已藏" else "收藏",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                            style = MaterialTheme.typography.labelSmall,
                        )
                    }
                }
            }

            CopyableIdChipsRow(
                pid = candidate.pid,
                authorId = candidate.authorId,
                username = candidate.artist,
                onCopy = onCopyText,
                compact = true,
            )

            if (followTarget != null && onFollowAction != null) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    AuthorFollowActionPill(
                        target = followTarget,
                        state = followState,
                        onClickFollow = { onFollowAction(followTarget) },
                        onClickUnfollow = { onUnfollowRequest?.invoke(followTarget) },
                        onClickConnectAccount = { onOpenSocialLogin?.invoke(followTarget.platform) },
                        onClickRetryOrWeb = { onRetryOrWebFollow?.invoke(followTarget) },
                        compact = true,
                    )
                }
            }
        }
    }
}

@Composable
private fun EmptyStartView(
    enabledSites: List<SearchSiteConfig>,
    proxyVpnDetail: String,
    isProxyActive: Boolean,
    serverSettings: ServerConnectionSettings,
    sauceNaoKeyConfigured: Boolean = true,
    historyCount: Int = 0,
    onPickImage: () -> Unit,
    onPasteImageUrl: () -> Unit = {},
    onOpenHistory: () -> Unit = {},
    onOpenSites: () -> Unit,
    onOpenServerSettings: () -> Unit,
    onOpenSauceNaoApiPage: () -> Unit = {},
) {
    val sshConfigured = when (serverSettings.connectionMode) {
        ConnectionMode.SSH_TUNNEL ->
            serverSettings.sshHost.isNotBlank() &&
                serverSettings.apiToken.isNotBlank() &&
                (serverSettings.sshPassword.isNotBlank() || serverSettings.sshPrivateKey.isNotBlank())
        ConnectionMode.LOCAL_FORWARDED_PORT ->
            serverSettings.localForwardedUrl.isNotBlank() && serverSettings.apiToken.isNotBlank()
        ConnectionMode.DIRECT_HTTP ->
            serverSettings.directHttpUrl.isNotBlank() && serverSettings.apiToken.isNotBlank()
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 14.dp),
        verticalArrangement = Arrangement.spacedBy(14.dp),
    ) {
        // 1. Hero Card with gradient accent and crisp vector badge
        Card(
            shape = RoundedCornerShape(24.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            elevation = CardDefaults.cardElevation(defaultElevation = 2.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .background(
                        Brush.linearGradient(
                            colors = listOf(
                                MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.65f),
                                MaterialTheme.colorScheme.tertiaryContainer.copy(alpha = 0.45f),
                            ),
                        ),
                    )
                    .padding(18.dp),
            ) {
                Column(verticalArrangement = Arrangement.spacedBy(14.dp)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(14.dp),
                    ) {
                        Box(
                            modifier = Modifier
                                .size(52.dp)
                                .clip(RoundedCornerShape(16.dp))
                                .background(
                                    Brush.linearGradient(
                                        colors = listOf(
                                            MaterialTheme.colorScheme.primary,
                                            MaterialTheme.colorScheme.tertiary,
                                        ),
                                    ),
                                ),
                            contentAlignment = Alignment.Center,
                        ) {
                            Icon(
                                imageVector = TracerIcons.Search,
                                contentDescription = null,
                                tint = Color.White,
                                modifier = Modifier.size(26.dp),
                            )
                        }

                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "多引擎二次元溯源",
                                style = MaterialTheme.typography.titleLarge,
                                fontWeight = FontWeight.Bold,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            Spacer(Modifier.height(2.dp))
                            Text(
                                text = "文件名 PID/drawn_by 秒直出 · 多站并行秒搜 · AI 考据",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }

                    // Clean 1-line flow chips so share steps never wrap mid-word
                    Surface(
                        shape = RoundedCornerShape(14.dp),
                        color = MaterialTheme.colorScheme.surface.copy(alpha = 0.85f),
                        modifier = Modifier.fillMaxWidth(),
                    ) {
                        Row(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 12.dp, vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                        ) {
                            Icon(
                                imageVector = TracerIcons.ShareUpload,
                                contentDescription = null,
                                tint = MaterialTheme.colorScheme.primary,
                                modifier = Modifier.size(20.dp),
                            )
                            Text(
                                text = "在系统相册或截屏悬浮窗点「分享」，选本应用即可零等待并行搜图",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurface,
                            )
                        }
                    }

                    Button(
                        onClick = onPickImage,
                        shape = RoundedCornerShape(14.dp),
                        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(min = 50.dp),
                    ) {
                        Icon(
                            imageVector = TracerIcons.ImagePick,
                            contentDescription = null,
                            modifier = Modifier.size(18.dp),
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            text = "从文件 / 相册导入图片搜图",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        OutlinedButton(
                            onClick = onPasteImageUrl,
                            shape = RoundedCornerShape(12.dp),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                            modifier = Modifier
                                .weight(1f)
                                .heightIn(min = 42.dp),
                        ) {
                            Icon(
                                imageVector = TracerIcons.Copy,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp),
                            )
                            Spacer(Modifier.width(6.dp))
                            Text(
                                text = "粘贴图片链接",
                                maxLines = 1,
                                softWrap = false,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                        if (historyCount > 0) {
                            OutlinedButton(
                                onClick = onOpenHistory,
                                shape = RoundedCornerShape(12.dp),
                                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                                modifier = Modifier.heightIn(min = 42.dp),
                            ) {
                                Icon(
                                    imageVector = TracerIcons.History,
                                    contentDescription = null,
                                    modifier = Modifier.size(16.dp),
                                )
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    text = "历史 ($historyCount)",
                                    maxLines = 1,
                                    softWrap = false,
                                )
                            }
                        }
                    }
                }
            }
        }

        // 2. Parallel Search Engines Pill Card (prevents mid-word line breaks across site names)
        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(10.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(
                            imageVector = TracerIcons.Globe,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(
                            text = "并行识图引擎 (${enabledSites.size})",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                        )
                    }
                    TextButton(
                        onClick = onOpenSites,
                        contentPadding = PaddingValues(horizontal = 8.dp, vertical = 2.dp),
                    ) {
                        Text("管理 / 自定义", maxLines = 1, softWrap = false)
                    }
                }

                FlowRow(
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    enabledSites.forEach { site ->
                        Surface(
                            shape = RoundedCornerShape(50),
                            color = MaterialTheme.colorScheme.surfaceContainerLow,
                            border = BorderStroke(1.dp, MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f)),
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(5.dp),
                            ) {
                                Text(
                                    text = site.name,
                                    style = MaterialTheme.typography.labelMedium,
                                    fontWeight = FontWeight.Medium,
                                    maxLines = 1,
                                    softWrap = false,
                                )
                                if (site.badge.isNotBlank()) {
                                    Text(
                                        text = site.badge,
                                        style = MaterialTheme.typography.labelSmall,
                                        color = MaterialTheme.colorScheme.primary,
                                        maxLines = 1,
                                        softWrap = false,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }

        // 2.5 Optional SauceNAO API Key guidance card (shown until a key is configured)
        if (!sauceNaoKeyConfigured) {
            Card(
                shape = RoundedCornerShape(20.dp),
                colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
                elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
                modifier = Modifier.fillMaxWidth(),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Icon(
                            imageVector = TracerIcons.Settings,
                            contentDescription = null,
                            tint = MaterialTheme.colorScheme.primary,
                            modifier = Modifier.size(18.dp),
                        )
                        Text(
                            text = "SauceNAO API Key 未配置（可选）",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    Text(
                        text = "当前使用 SauceNAO 网页匿名额度。免费注册并填入 API Key 可提升每 30 秒及每日请求额度，" +
                            "减少「额度已用尽 / 触发 30 秒频次限制」中断。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        OutlinedButton(
                            onClick = onOpenSauceNaoApiPage,
                            shape = RoundedCornerShape(12.dp),
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                        ) {
                            Icon(
                                imageVector = TracerIcons.OpenInNew,
                                contentDescription = null,
                                modifier = Modifier.size(15.dp),
                            )
                            Spacer(Modifier.width(6.dp))
                            Text("去浏览器获取 API Key", maxLines = 1, softWrap = false)
                        }
                        TextButton(
                            onClick = onOpenServerSettings,
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text("去设置填写", maxLines = 1, softWrap = false)
                        }
                    }
                }
            }
        }

        // 3. Network & Remote AI Server Status Card
        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Box(
                        modifier = Modifier
                            .size(10.dp)
                            .clip(CircleShape)
                            .background(if (isProxyActive) Color(0xFF2E7D32) else Color(0xFFEF6C00)),
                    )
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = if (isProxyActive) "手机代理已开启 ($proxyVpnDetail)" else "当前为本地直连模式",
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = if (isProxyActive) {
                                "可直接访问全部外网识图站（已自动禁用服务器流量中转）"
                            } else {
                                "国内直连站点可用；访问外网识图站请先开代理"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f))

                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Icon(
                        imageVector = TracerIcons.Sparkles,
                        contentDescription = null,
                        tint = if (sshConfigured) MaterialTheme.colorScheme.primary else MaterialTheme.colorScheme.outline,
                        modifier = Modifier.size(18.dp),
                    )
                    Column(modifier = Modifier.weight(1f)) {
                        Text(
                            text = if (sshConfigured) "自建 AI 溯源服务已就绪 (按需直连)" else "自建 AI 溯源服务待配置",
                            style = MaterialTheme.typography.labelLarge,
                            fontWeight = FontWeight.SemiBold,
                        )
                        Text(
                            text = "平时 0 流量 0 耗电；仅点「AI 溯源」时唤醒 Flash 快筛 / Pro 联网深搜",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }

        // 4. Equal-Height Quick Action Row (IntrinsicSize.Min + single-line labels)
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .height(IntrinsicSize.Min),
            horizontalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            OutlinedButton(
                onClick = onOpenSites,
                shape = RoundedCornerShape(14.dp),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 10.dp),
                modifier = Modifier
                    .weight(1f)
                    .fillMaxHeight()
                    .heightIn(min = 48.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.Globe,
                    contentDescription = null,
                    modifier = Modifier.size(17.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "管理识图源",
                    maxLines = 1,
                    softWrap = false,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            OutlinedButton(
                onClick = onOpenServerSettings,
                shape = RoundedCornerShape(14.dp),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 10.dp),
                modifier = Modifier
                    .weight(1f)
                    .fillMaxHeight()
                    .heightIn(min = 48.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.Server,
                    contentDescription = null,
                    modifier = Modifier.size(17.dp),
                )
                Spacer(Modifier.width(6.dp))
                Text(
                    text = "服务端配置",
                    maxLines = 1,
                    softWrap = false,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}
