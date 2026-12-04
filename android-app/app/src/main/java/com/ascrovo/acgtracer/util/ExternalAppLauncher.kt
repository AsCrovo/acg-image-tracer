package com.ascrovo.acgtracer.util

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.content.pm.ResolveInfo
import android.net.Uri
import android.os.Build

data class InstalledPixivApp(
    val packageName: String,
    val label: String,
)

/**
 * Resolves and launches external links cleanly, waking installed native apps
 * (especially Pixiv Viewer / PixEz / Shaft / official Pixiv and X/Twitter)
 * before falling back to the system browser.
 */
object ExternalAppLauncher {

    const val PKG_PIXIV_VIEWER = "org.eu.cocomi.pxvek"

    private val KNOWN_THIRD_PARTY_PIXIV_PACKAGES = setOf(
        PKG_PIXIV_VIEWER,
        "ceui.lisa.pixiv",
        "com.perol.asdpl.pixivez",
        "com.perol.pixez",
    )

    private val KNOWN_PIXIV_PACKAGES_IN_ORDER = listOf(
        PKG_PIXIV_VIEWER,
        "ceui.lisa.pixiv",
        "com.perol.asdpl.pixivez",
        "com.perol.pixez",
        "jp.pxv.android",
    )

    private val PIXIV_ARTWORK_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_LEGACY_ILLUST_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/member_illust\.php\?[^#]*\billust_id=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_CDN_RE = Regex(
        """https?://i\.pximg\.net/.*/(\d{5,})_p\d+""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_USER_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?users/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_LEGACY_USER_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/member\.php\?[^#]*\bid=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_STATUS_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/([A-Za-z0-9_]{1,30})/status/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_HOST_RE = Regex(
        """^https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/""",
        RegexOption.IGNORE_CASE,
    )
    private val RESERVED_X_HANDLES = setOf("i", "home", "search", "explore", "intent", "hashtag", "settings")

    fun normalizeUrlForLaunch(rawUrl: String): String {
        val unwrapped = WebResultExtractor.unwrapRedirectUrl(rawUrl)
        if (unwrapped.isBlank()) return ""

        PIXIV_ARTWORK_RE.find(unwrapped)?.let {
            return "https://www.pixiv.net/artworks/${it.groupValues[1]}"
        }
        PIXIV_LEGACY_ILLUST_RE.find(unwrapped)?.let {
            return "https://www.pixiv.net/artworks/${it.groupValues[1]}"
        }
        PIXIV_CDN_RE.find(unwrapped)?.let {
            return "https://www.pixiv.net/artworks/${it.groupValues[1]}"
        }
        PIXIV_USER_RE.find(unwrapped)?.let {
            return "https://www.pixiv.net/users/${it.groupValues[1]}"
        }
        PIXIV_LEGACY_USER_RE.find(unwrapped)?.let {
            return "https://www.pixiv.net/users/${it.groupValues[1]}"
        }
        X_STATUS_RE.find(unwrapped)?.let {
            return "https://x.com/${it.groupValues[1]}/status/${it.groupValues[2]}"
        }
        if (X_HOST_RE.containsMatchIn(unwrapped)) {
            return X_HOST_RE.replace(unwrapped, "https://x.com/")
        }
        return unwrapped
    }

    fun isPixivUrl(url: String): Boolean {
        val norm = normalizeUrlForLaunch(url)
        return norm.startsWith("https://www.pixiv.net/", ignoreCase = true) ||
            norm.startsWith("pixiv://", ignoreCase = true) ||
            norm.startsWith("pxvek://", ignoreCase = true)
    }

    fun buildPixivCandidateUris(normalizedUrl: String): List<String> {
        val out = linkedSetOf<String>()
        if (normalizedUrl.isNotBlank()) out += normalizedUrl

        PIXIV_ARTWORK_RE.find(normalizedUrl)?.let { m ->
            val pid = m.groupValues[1]
            out += "pixiv://illusts/$pid"
            out += "pxvek://artworks/$pid"
        }
        PIXIV_USER_RE.find(normalizedUrl)?.let { m ->
            val uid = m.groupValues[1]
            out += "pixiv://users/$uid"
            out += "pxvek://users/$uid"
        }
        return out.toList()
    }

    fun buildAlternateAppUris(normalizedUrl: String): List<String> {
        if (normalizedUrl.isBlank()) return emptyList()
        if (isPixivUrl(normalizedUrl)) {
            return buildPixivCandidateUris(normalizedUrl)
        }
        if (normalizedUrl.startsWith("https://x.com/", ignoreCase = true)) {
            return listOf(
                normalizedUrl,
                normalizedUrl.replaceFirst("https://x.com/", "https://twitter.com/", ignoreCase = true),
            )
        }
        return listOf(normalizedUrl)
    }

    fun rankPixivHandlerPackage(
        packageName: String,
        appLabel: String = "",
        preferredPackage: String = "",
    ): Int {
        val pkg = packageName.trim()
        val label = appLabel.trim()
        val pref = preferredPackage.trim()
        if (pref.isNotEmpty() && pkg.equals(pref, ignoreCase = true)) {
            return 0
        }
        val lowerPkg = pkg.lowercase()
        val lowerLabel = label.lowercase()
        if (lowerPkg == PKG_PIXIV_VIEWER ||
            lowerPkg.contains("pxvek") ||
            lowerPkg.contains("pixivviewer") ||
            lowerPkg.contains("pixiv_viewer") ||
            lowerPkg.contains("pixiv.viewer") ||
            lowerLabel.contains("pixiv viewer")
        ) {
            return 10
        }
        if (lowerPkg in KNOWN_THIRD_PARTY_PIXIV_PACKAGES ||
            (lowerPkg != "jp.pxv.android" && lowerPkg.contains("pixiv"))
        ) {
            return 20
        }
        if (lowerPkg == "jp.pxv.android") {
            return 30
        }
        return 40
    }

    fun shouldPreferNativeAppFromWebView(url: String): Boolean {
        val norm = normalizeUrlForLaunch(url)
        if (norm.isBlank()) return false
        if (PIXIV_ARTWORK_RE.containsMatchIn(norm) || PIXIV_USER_RE.containsMatchIn(norm)) {
            return true
        }
        if (X_STATUS_RE.containsMatchIn(norm)) {
            return true
        }
        val profileMatch = Regex("""^https://x\.com/([A-Za-z0-9_]{1,30})/?$""", RegexOption.IGNORE_CASE)
            .find(norm)
        if (profileMatch != null && profileMatch.groupValues[1].lowercase() !in RESERVED_X_HANDLES) {
            return true
        }
        return false
    }

    fun openButtonLabelForUrl(url: String): String {
        val norm = normalizeUrlForLaunch(url)
        return when {
            norm.startsWith("https://www.pixiv.net/", ignoreCase = true) ||
                norm.startsWith("pixiv://", ignoreCase = true) ||
                norm.startsWith("pxvek://", ignoreCase = true) -> "在 Pixiv App / Viewer 打开"
            norm.startsWith("https://x.com/", ignoreCase = true) ||
                norm.startsWith("https://twitter.com/", ignoreCase = true) -> "在 X App 打开"
            norm.contains("bilibili.com/", ignoreCase = true) -> "在 B站 / 原帖打开"
            else -> "打开原帖 / 作品页"
        }
    }

    fun detectInstalledPixivApps(context: Context): List<InstalledPixivApp> {
        val pm = context.packageManager
        val browsers = queryBrowserPackages(pm)
        val selfPkg = context.packageName
        val discovered = linkedMapOf<String, InstalledPixivApp>()

        for (probeUri in listOf("https://www.pixiv.net/artworks/1", "pixiv://illusts/1", "pxvek://artworks/1")) {
            val resolved = queryHandlers(pm, Intent(Intent.ACTION_VIEW, Uri.parse(probeUri)))
            for (ri in resolved) {
                val pkg = ri.activityInfo?.packageName ?: continue
                if (pkg == selfPkg || pkg in browsers) continue
                val label = ri.loadLabel(pm).toString().ifBlank { pkg }
                discovered.putIfAbsent(pkg, InstalledPixivApp(pkg, label))
            }
        }

        for (pkg in KNOWN_PIXIV_PACKAGES_IN_ORDER) {
            if (pkg in discovered) continue
            runCatching {
                val appInfo = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                    pm.getApplicationInfo(pkg, PackageManager.ApplicationInfoFlags.of(0))
                } else {
                    @Suppress("DEPRECATION")
                    pm.getApplicationInfo(pkg, 0)
                }
                val label = pm.getApplicationLabel(appInfo).toString().ifBlank { pkg }
                discovered[pkg] = InstalledPixivApp(pkg, label)
            }
        }

        return discovered.values.sortedBy { rankPixivHandlerPackage(it.packageName, it.label) }
    }

    fun hasNativeAppHandler(
        context: Context,
        rawUrl: String,
        preferredPixivPackage: String = "",
    ): Boolean {
        val norm = normalizeUrlForLaunch(rawUrl)
        if (norm.isBlank()) return false
        val pm = context.packageManager
        val browsers = queryBrowserPackages(pm)
        val selfPkg = context.packageName
        for (uri in buildAlternateAppUris(norm)) {
            val handlers = queryHandlers(pm, Intent(Intent.ACTION_VIEW, Uri.parse(uri)))
            if (handlers.any {
                    val pkg = it.activityInfo?.packageName
                    !pkg.isNullOrBlank() && pkg != selfPkg && pkg !in browsers
                }
            ) {
                return true
            }
        }
        if (isPixivUrl(norm)) {
            val targetPkg = preferredPixivPackage.trim().ifBlank { PKG_PIXIV_VIEWER }
            if (isPackageInstalled(pm, targetPkg)) {
                return true
            }
        }
        return false
    }

    /**
     * Launches a native non-browser handler when [preferNativeApp] is enabled (ranking Pixiv Viewer
     * highest for Pixiv URLs), and falls back cleanly to standard ACTION_VIEW if none succeeds.
     * Returns true if a native non-browser handler handled the URL, or false when only web fallback ran.
     */
    fun openUrl(
        context: Context,
        rawUrl: String,
        preferNativeApp: Boolean = true,
        preferredPixivPackage: String = "",
    ): Boolean {
        val normalized = normalizeUrlForLaunch(rawUrl)
        if (normalized.isBlank()) return false

        if (preferNativeApp && (normalized.startsWith("http://", true) || normalized.startsWith("https://", true) ||
                normalized.startsWith("pixiv://", true) || normalized.startsWith("pxvek://", true))
        ) {
            if (tryLaunchNativeHandler(context, normalized, preferredPixivPackage)) {
                return true
            }
        }

        runCatching {
            context.startActivity(
                Intent(Intent.ACTION_VIEW, Uri.parse(normalized)).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                },
            )
        }
        return false
    }

    fun tryLaunchNativeHandler(
        context: Context,
        normalizedUrl: String,
        preferredPixivPackage: String = "",
    ): Boolean {
        val pm = context.packageManager
        val browsers = queryBrowserPackages(pm)
        val selfPkg = context.packageName
        val candidateUris = buildAlternateAppUris(normalizedUrl)
        val pixivLink = isPixivUrl(normalizedUrl)

        data class CandidateLaunch(
            val uri: String,
            val packageName: String,
            val activityName: String,
            val label: String,
            val rank: Int,
            val uriOrder: Int,
        )

        val candidates = mutableListOf<CandidateLaunch>()
        candidateUris.forEachIndexed { uriOrder, uri ->
            val handlers = queryHandlers(pm, Intent(Intent.ACTION_VIEW, Uri.parse(uri)))
            for (ri in handlers) {
                val ai = ri.activityInfo ?: continue
                val pkg = ai.packageName ?: continue
                if (pkg == selfPkg || pkg in browsers) continue
                val label = ri.loadLabel(pm).toString()
                val rank = if (pixivLink) {
                    rankPixivHandlerPackage(pkg, label, preferredPixivPackage)
                } else {
                    if (preferredPixivPackage.isNotBlank() && pkg == preferredPixivPackage) 0 else 10
                }
                candidates += CandidateLaunch(
                    uri = uri,
                    packageName = pkg,
                    activityName = ai.name,
                    label = label,
                    rank = rank,
                    uriOrder = uriOrder,
                )
            }
        }

        val sorted = candidates.sortedWith(compareBy<CandidateLaunch> { it.rank }.thenBy { it.uriOrder })
        for (c in sorted) {
            val okByClass = runCatching {
                context.startActivity(
                    Intent(Intent.ACTION_VIEW, Uri.parse(c.uri)).apply {
                        setClassName(c.packageName, c.activityName)
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    },
                )
                true
            }.getOrDefault(false)
            if (okByClass) return true

            val okByPkg = runCatching {
                context.startActivity(
                    Intent(Intent.ACTION_VIEW, Uri.parse(c.uri)).apply {
                        setPackage(c.packageName)
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    },
                )
                true
            }.getOrDefault(false)
            if (okByPkg) return true
        }

        // Fallback for Pixiv Viewer APKs without manifest https deep-link filters: try ACTION_SEND text/plain
        if (pixivLink) {
            val viewerTargets = listOfNotNull(
                preferredPixivPackage.trim().takeIf { it.isNotEmpty() },
                PKG_PIXIV_VIEWER,
            ).distinct()
            for (pkg in viewerTargets) {
                if (!isPackageInstalled(pm, pkg)) continue
                val sendIntent = Intent(Intent.ACTION_SEND).apply {
                    type = "text/plain"
                    putExtra(Intent.EXTRA_TEXT, normalizedUrl)
                    setPackage(pkg)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                if (queryHandlers(pm, sendIntent).isNotEmpty()) {
                    val sent = runCatching {
                        context.startActivity(sendIntent)
                        true
                    }.getOrDefault(false)
                    if (sent) return true
                }
            }
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            for (uri in candidateUris) {
                val ok = runCatching {
                    context.startActivity(
                        Intent(Intent.ACTION_VIEW, Uri.parse(uri)).apply {
                            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_REQUIRE_NON_BROWSER)
                        },
                    )
                    true
                }.getOrDefault(false)
                if (ok) return true
            }
        }

        return false
    }

    private fun queryBrowserPackages(pm: PackageManager): Set<String> {
        val probe = Intent(Intent.ACTION_VIEW, Uri.parse("https://example.com/"))
        return queryHandlers(pm, probe)
            .mapNotNull { it.activityInfo?.packageName }
            .toHashSet()
    }

    private fun queryHandlers(pm: PackageManager, intent: Intent): List<ResolveInfo> {
        return runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.queryIntentActivities(intent, PackageManager.ResolveInfoFlags.of(PackageManager.MATCH_ALL.toLong()))
            } else {
                @Suppress("DEPRECATION")
                pm.queryIntentActivities(intent, PackageManager.MATCH_ALL)
            }
        }.getOrDefault(emptyList())
    }

    private fun isPackageInstalled(pm: PackageManager, packageName: String): Boolean {
        return runCatching {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                pm.getPackageInfo(packageName, PackageManager.PackageInfoFlags.of(0))
            } else {
                @Suppress("DEPRECATION")
                pm.getPackageInfo(packageName, 0)
            }
            true
        }.getOrDefault(false)
    }
}
