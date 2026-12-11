package com.ascrovo.acgtracer.util

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import java.net.URI
import java.net.URLDecoder
import kotlin.math.roundToInt

@Serializable
data class WebExtractedCandidate(
    val siteId: String = "",
    val siteName: String = "",
    val sourceUrl: String = "",
    val platform: String = "",
    val pid: String = "",
    val artist: String = "",
    val authorId: String = "",
    val title: String = "",
    val similarity: Int = 0,
    val confirmedByNavigation: Boolean = false,
    val originalSourceUrl: String = "",
    val originalPlatform: String = "",
) {
    val preferredOpenUrl: String
        get() = originalSourceUrl.ifBlank { sourceUrl }

    val preferredPlatform: String
        get() = originalPlatform.ifBlank { platform.ifBlank { siteName } }

    val booruPostUrl: String
        get() = sourceUrl.takeIf { originalSourceUrl.isNotBlank() && it != originalSourceUrl }.orEmpty()
}

data class ParsedSourceLink(
    val canonicalUrl: String,
    val platform: String,
    val pid: String = "",
    val artistHint: String = "",
    val authorIdHint: String = "",
    val isArtworkPage: Boolean = false,
)

@Serializable
private data class ExtractedCandidateDto(
    val url: String = "",
    val artist: String = "",
    val authorId: String = "",
    val authorUrl: String = "",
    val title: String = "",
    val similarity: Double? = null,
    val bestMatch: Boolean = false,
)

@Serializable
private data class ExtractedPayloadDto(
    val pageUrl: String = "",
    val pageTitle: String = "",
    val candidates: List<ExtractedCandidateDto> = emptyList(),
)

object WebResultExtractor {

    private val json = Json {
        ignoreUnknownKeys = true
        isLenient = true
        coerceInputValues = true
    }

    private val PIXIV_ARTWORK_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_LEGACY_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/member_illust\.php\?[^#]*\billust_id=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_USER_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?users/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_MEMBER_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/member\.php\?[^#]*\bid=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_AUTHOR_URL_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/([A-Za-z0-9_]{1,30})(?:[/?#]|$)""",
        RegexOption.IGNORE_CASE,
    )
    private val RESERVED_X_HANDLES = setOf("i", "home", "search", "explore", "intent", "hashtag", "settings")
    private val PIXIV_CDN_RE = Regex(
        """https?://i\.pximg\.net/.*/(\d{5,})_p\d+""",
        RegexOption.IGNORE_CASE,
    )
    private val DANBOORU_RE = Regex(
        """https?://(danbooru|safebooru)\.donmai\.us/posts/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val YANDERE_RE = Regex(
        """https?://yande\.re/post/show/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val KONACHAN_RE = Regex(
        """https?://konachan\.(com|net)/post/show/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val GELBOORU_RE = Regex(
        """https?://gelbooru\.com/index\.php\?[^#]*\bid=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val TWITTER_STATUS_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:twitter|x)\.com/([A-Za-z0-9_]{1,30})/status/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val EHENTAI_RE = Regex(
        """https?://(e-hentai|exhentai)\.org/g/(\d+)/([0-9a-fA-F]+)""",
        RegexOption.IGNORE_CASE,
    )
    private val NHENTAI_RE = Regex(
        """https?://nhentai\.net/g/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val SANKAKU_RE = Regex(
        """https?://chan\.sankakucomplex\.com/(?:[a-z]{2}/)?posts?/([A-Za-z0-9]+)""",
        RegexOption.IGNORE_CASE,
    )
    private val ANILIST_RE = Regex(
        """https?://anilist\.co/anime/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val MAL_RE = Regex(
        """https?://myanimelist\.net/anime/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val BILIBILI_OPUS_RE = Regex(
        """https?://(?:www\.)?bilibili\.com/opus/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val BILIBILI_DYNAMIC_RE = Regex(
        """https?://t\.bilibili\.com/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val ARTSTATION_RE = Regex(
        """https?://(?:www\.)?artstation\.com/artwork/([A-Za-z0-9]+)""",
        RegexOption.IGNORE_CASE,
    )
    private val ZEROCHAN_RE = Regex(
        """https?://(?:www\.)?zerochan\.net/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val MIYOUSHE_RE = Regex(
        """https?://(?:www\.)?miyoushe\.com/[^/]+/article/(\d+)""",
        RegexOption.IGNORE_CASE,
    )

    private val HIGH_TRUST_PLATFORMS = setOf(
        "Pixiv",
        "Danbooru",
        "Safebooru",
        "Yande.re",
        "Konachan",
        "Gelbooru",
        "X/Twitter",
    )

    fun unwrapRedirectUrl(rawUrl: String): String {
        var current = rawUrl.trim()
        if (current.isEmpty()) return ""
        if (current.startsWith("//")) {
            current = "https:$current"
        }
        repeat(2) {
            if (!current.startsWith("http://", ignoreCase = true) &&
                !current.startsWith("https://", ignoreCase = true)
            ) {
                return@repeat
            }
            val uri = runCatching { URI(current) }.getOrNull() ?: return@repeat
            val host = uri.host?.lowercase().orEmpty()
            val path = uri.path?.lowercase().orEmpty()
            val query = uri.rawQuery ?: return@repeat
            val shouldUnwrap = (host.contains("google.") && (path.startsWith("/url") || path.startsWith("/imgres"))) ||
                (host.contains("bing.com") && path.startsWith("/ck")) ||
                (host.contains("yandex.") && path.contains("clck")) ||
                path.contains("redirect") ||
                path.endsWith("/out")
            if (!shouldUnwrap) return@repeat

            val params = parseQueryParams(query)
            val candidateKeys = listOf("url", "q", "imgrefurl", "u", "target")
            val nextUrl = candidateKeys.firstNotNullOfOrNull { key ->
                params[key]?.trim()?.let { v ->
                    when {
                        v.startsWith("//") -> "https:$v"
                        v.startsWith("http://", ignoreCase = true) ||
                            v.startsWith("https://", ignoreCase = true) -> v
                        else -> null
                    }
                }
            } ?: return@repeat
            if (nextUrl == current) return@repeat
            current = nextUrl
        }
        return current
    }

    fun parseSourceLink(rawUrl: String): ParsedSourceLink? {
        val unwrapped = unwrapRedirectUrl(rawUrl)
        if (!unwrapped.startsWith("http://", ignoreCase = true) &&
            !unwrapped.startsWith("https://", ignoreCase = true)
        ) {
            return null
        }

        PIXIV_ARTWORK_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.pixiv.net/artworks/$pid",
                platform = "Pixiv",
                pid = pid,
                isArtworkPage = true,
            )
        }
        PIXIV_LEGACY_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.pixiv.net/artworks/$pid",
                platform = "Pixiv",
                pid = pid,
                isArtworkPage = true,
            )
        }
        PIXIV_CDN_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.pixiv.net/artworks/$pid",
                platform = "Pixiv",
                pid = pid,
                isArtworkPage = true,
            )
        }
        DANBOORU_RE.find(unwrapped)?.let { m ->
            val hostPrefix = m.groupValues[1].lowercase()
            val pid = m.groupValues[2]
            val platform = if (hostPrefix == "safebooru") "Safebooru" else "Danbooru"
            return ParsedSourceLink(
                canonicalUrl = "https://$hostPrefix.donmai.us/posts/$pid",
                platform = platform,
                pid = pid,
                isArtworkPage = true,
            )
        }
        YANDERE_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://yande.re/post/show/$pid",
                platform = "Yande.re",
                pid = pid,
                isArtworkPage = true,
            )
        }
        KONACHAN_RE.find(unwrapped)?.let { m ->
            val tld = m.groupValues[1].lowercase()
            val pid = m.groupValues[2]
            return ParsedSourceLink(
                canonicalUrl = "https://konachan.$tld/post/show/$pid",
                platform = "Konachan",
                pid = pid,
                isArtworkPage = true,
            )
        }
        GELBOORU_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://gelbooru.com/index.php?page=post&s=view&id=$pid",
                platform = "Gelbooru",
                pid = pid,
                isArtworkPage = true,
            )
        }
        TWITTER_STATUS_RE.find(unwrapped)?.let { m ->
            val handle = m.groupValues[1]
            val statusId = m.groupValues[2]
            val isGeneric = handle.equals("i", ignoreCase = true)
            val artistHint = if (isGeneric) "" else "@$handle"
            val authorIdHint = if (isGeneric) "" else handle
            return ParsedSourceLink(
                canonicalUrl = "https://x.com/$handle/status/$statusId",
                platform = "X/Twitter",
                pid = statusId,
                artistHint = artistHint,
                authorIdHint = authorIdHint,
                isArtworkPage = true,
            )
        }
        EHENTAI_RE.find(unwrapped)?.let { m ->
            val hostPrefix = m.groupValues[1].lowercase()
            val gid = m.groupValues[2]
            val token = m.groupValues[3]
            return ParsedSourceLink(
                canonicalUrl = "https://$hostPrefix.org/g/$gid/$token/",
                platform = "E-Hentai",
                pid = "$gid/$token",
                isArtworkPage = true,
            )
        }
        NHENTAI_RE.find(unwrapped)?.let { m ->
            val gid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://nhentai.net/g/$gid/",
                platform = "nHentai",
                pid = gid,
                isArtworkPage = true,
            )
        }
        SANKAKU_RE.find(unwrapped)?.let { m ->
            val pid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://chan.sankakucomplex.com/posts/$pid",
                platform = "Sankaku",
                pid = pid,
                isArtworkPage = true,
            )
        }
        ANILIST_RE.find(unwrapped)?.let { m ->
            val aid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://anilist.co/anime/$aid",
                platform = "Anime",
                pid = aid,
                isArtworkPage = true,
            )
        }
        MAL_RE.find(unwrapped)?.let { m ->
            val aid = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://myanimelist.net/anime/$aid",
                platform = "Anime",
                pid = aid,
                isArtworkPage = true,
            )
        }
        BILIBILI_OPUS_RE.find(unwrapped)?.let { m ->
            val id = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.bilibili.com/opus/$id",
                platform = "Bilibili",
                pid = id,
                isArtworkPage = true,
            )
        }
        BILIBILI_DYNAMIC_RE.find(unwrapped)?.let { m ->
            val id = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://t.bilibili.com/$id",
                platform = "Bilibili",
                pid = id,
                isArtworkPage = true,
            )
        }
        ARTSTATION_RE.find(unwrapped)?.let { m ->
            val id = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.artstation.com/artwork/$id",
                platform = "ArtStation",
                pid = id,
                isArtworkPage = true,
            )
        }
        ZEROCHAN_RE.find(unwrapped)?.let { m ->
            val id = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = "https://www.zerochan.net/$id",
                platform = "Zerochan",
                pid = id,
                isArtworkPage = true,
            )
        }
        MIYOUSHE_RE.find(unwrapped)?.let { m ->
            val id = m.groupValues[1]
            return ParsedSourceLink(
                canonicalUrl = unwrapped,
                platform = "Miyoushe",
                pid = id,
                isArtworkPage = true,
            )
        }

        if (isSearchEngineSelfUrl(unwrapped)) {
            return null
        }

        return ParsedSourceLink(
            canonicalUrl = unwrapped,
            platform = inferHostPlatform(unwrapped),
            isArtworkPage = false,
        )
    }

    fun cleanPageTitle(rawTitle: String): String {
        var title = rawTitle.trim()
        if (title.isEmpty()) return ""
        val suffixPatterns = listOf(
            Regex("""\s*[-–|]\s*pixiv$""", RegexOption.IGNORE_CASE),
            Regex("""\s*\|\s*Danbooru$""", RegexOption.IGNORE_CASE),
            Regex("""\s*\|\s*Safebooru$""", RegexOption.IGNORE_CASE),
            Regex("""\s*-\s*yande\.re$""", RegexOption.IGNORE_CASE),
            Regex("""\s*-\s*Konachan.*$""", RegexOption.IGNORE_CASE),
            Regex("""\s*-\s*Gelbooru$""", RegexOption.IGNORE_CASE),
            Regex("""\s*/\s*X$""", RegexOption.IGNORE_CASE),
            Regex("""\s*-\s*E-Hentai.*$""", RegexOption.IGNORE_CASE),
        )
        for (re in suffixPatterns) {
            title = re.replace(title, "").trim()
        }
        return title
    }

    fun extractAuthorIdFromUrl(rawUrl: String): String {
        val unwrapped = unwrapRedirectUrl(rawUrl)
        if (unwrapped.isBlank()) return ""
        PIXIV_USER_RE.find(unwrapped)?.let { return it.groupValues[1] }
        PIXIV_MEMBER_RE.find(unwrapped)?.let { return it.groupValues[1] }
        TWITTER_STATUS_RE.find(unwrapped)?.let { m ->
            val handle = m.groupValues[1]
            if (!handle.equals("i", ignoreCase = true)) return handle
        }
        X_AUTHOR_URL_RE.find(unwrapped)?.let { m ->
            val handle = m.groupValues[1]
            if (handle.lowercase() !in RESERVED_X_HANDLES) return handle
        }
        return ""
    }

    fun parseExtractedPayload(
        siteId: String,
        siteName: String,
        jsonPayload: String,
    ): WebExtractedCandidate? {
        val cleanedPayload = decodeJsResultJson(jsonPayload)
        if (cleanedPayload.isBlank()) return null

        val payload = runCatching {
            json.decodeFromString(ExtractedPayloadDto.serializer(), cleanedPayload)
        }.getOrNull() ?: return null

        val navLink = parseSourceLink(payload.pageUrl)
        if (navLink != null && navLink.isArtworkPage) {
            val firstDto = payload.candidates.firstOrNull()
            val navArtist = firstDto?.artist?.trim().orEmpty().ifBlank { navLink.artistHint }
            val navAuthorId = firstDto?.authorId?.trim().orEmpty()
                .ifBlank { extractAuthorIdFromUrl(firstDto?.authorUrl.orEmpty()) }
                .ifBlank { navLink.authorIdHint }
            return WebExtractedCandidate(
                siteId = siteId,
                siteName = siteName,
                sourceUrl = navLink.canonicalUrl,
                platform = navLink.platform,
                pid = navLink.pid,
                artist = navArtist,
                authorId = navAuthorId,
                title = cleanPageTitle(payload.pageTitle),
                similarity = 0,
                confirmedByNavigation = true,
            )
        }

        val accepted = mutableListOf<WebExtractedCandidate>()
        for (dto in payload.candidates) {
            val parsed = if (dto.url.isNotBlank()) parseSourceLink(dto.url) else null
            val sim = (dto.similarity ?: 0.0).roundToInt().coerceIn(0, 100)
            val cleanArtist = dto.artist.trim().ifBlank { parsed?.artistHint.orEmpty() }
            val cleanAuthorId = dto.authorId.trim()
                .ifBlank { extractAuthorIdFromUrl(dto.authorUrl) }
                .ifBlank { parsed?.authorIdHint.orEmpty() }
            val cleanTitle = dto.title.trim()

            val passes = when (siteId) {
                "saucenao" -> sim >= 65 && (parsed != null || cleanArtist.isNotBlank() || cleanTitle.isNotBlank())
                "tracemoe" -> sim >= 85 && (cleanTitle.isNotBlank() || parsed != null)
                "iqdb", "iqdb_3d" -> parsed != null && (sim >= 70 || dto.bestMatch)
                "soutubot" -> sim >= 65 || (sim >= 55 && parsed?.isArtworkPage == true)
                "ascii2d" -> parsed?.isArtworkPage == true
                "ehentai" -> parsed?.platform == "E-Hentai"
                "animetrace" -> cleanTitle.isNotBlank()
                else -> parsed?.isArtworkPage == true
            }
            if (!passes) continue

            accepted += WebExtractedCandidate(
                siteId = siteId,
                siteName = siteName,
                sourceUrl = parsed?.canonicalUrl.orEmpty(),
                platform = parsed?.platform.orEmpty().ifBlank { siteName },
                pid = parsed?.pid.orEmpty(),
                artist = cleanArtist,
                authorId = cleanAuthorId,
                title = cleanTitle,
                similarity = sim,
                confirmedByNavigation = false,
            )
        }

        return accepted.maxByOrNull { candidateQualityScore(it) }
    }

    fun candidateQualityScore(candidate: WebExtractedCandidate): Int {
        var score = if (candidate.confirmedByNavigation) 1000 else 0
        score += when (candidate.siteId) {
            "saucenao" -> 160 + candidate.similarity
            "ascii2d" -> if (candidate.platform == "Pixiv" || candidate.platform == "X/Twitter") 210 else 155
            "ehentai" -> 170
            "iqdb", "iqdb_3d" -> 140 + candidate.similarity
            "tracemoe" -> 135 + candidate.similarity
            "soutubot" -> 130 + candidate.similarity
            "animetrace" -> 120
            else -> 110 + if (candidate.platform in HIGH_TRUST_PLATFORMS) 25 else 0
        }
        if (candidate.pid.isNotBlank()) score += 15
        if (candidate.authorId.isNotBlank()) score += 8
        if (candidate.artist.isNotBlank()) score += 15
        if (candidate.title.isNotBlank()) score += 10
        return score
    }

    fun shouldReplaceWebCandidate(
        existing: WebExtractedCandidate?,
        incoming: WebExtractedCandidate,
    ): Boolean {
        if (existing == null) return true
        if (incoming.confirmedByNavigation && !existing.confirmedByNavigation) return true
        if (incoming.confirmedByNavigation && existing.confirmedByNavigation && incoming.sourceUrl != existing.sourceUrl) {
            return true
        }
        if (!incoming.confirmedByNavigation && existing.confirmedByNavigation) return false
        if (existing.sourceUrl.isNotBlank() && existing.sourceUrl == incoming.sourceUrl) {
            val addsArtist = existing.artist.isBlank() && incoming.artist.isNotBlank()
            val addsAuthorId = existing.authorId.isBlank() && incoming.authorId.isNotBlank()
            val addsTitle = existing.title.isBlank() && incoming.title.isNotBlank()
            val addsOriginal = existing.originalSourceUrl.isBlank() && incoming.originalSourceUrl.isNotBlank()
            val raisesSim = incoming.similarity > existing.similarity
            if (addsArtist || addsAuthorId || addsTitle || addsOriginal || raisesSim) return true
        }
        return candidateQualityScore(incoming) > candidateQualityScore(existing)
    }

    fun toFilenameClueForEnrichment(candidate: WebExtractedCandidate): FilenameClue? {
        if (candidate.pid.isBlank()) return null
        val isBooruNeedingOrigin = candidate.platform in setOf(
            "Danbooru",
            "Safebooru",
            "Gelbooru",
            "Yande.re",
            "Konachan",
        ) && candidate.originalSourceUrl.isBlank()
        val isPixivNeedingMeta = candidate.platform == "Pixiv" &&
            (candidate.artist.isBlank() || candidate.authorId.isBlank())
        if (!isBooruNeedingOrigin && !isPixivNeedingMeta) return null

        return FilenameClue(
            matched = true,
            platform = candidate.platform,
            pid = candidate.pid,
            artist = candidate.artist,
            authorId = candidate.authorId,
            sourceUrl = candidate.sourceUrl,
            postUrl = candidate.sourceUrl,
            title = candidate.title,
            highConfidence = true,
        )
    }

    /**
     * Decides whether a recognized web-search hit should win over the local filename banner.
     * Unresolved (low-confidence / not-yet-enriched) filename clues must never hide a
     * recognized web result, otherwise the MD5 placeholder banner keeps overriding it.
     */
    fun shouldPreferWebResultOverFilenameBanner(
        clue: FilenameClue?,
        liveWebCand: WebExtractedCandidate?,
        isWebSearchBypassed: Boolean,
    ): Boolean {
        if (liveWebCand == null) return false
        if (clue == null || !clue.matched) return true
        if (isWebSearchBypassed) return true
        val isUnresolvedMd5 = clue.platform.equals("MD5", ignoreCase = true) && !clue.enriched
        val isUnresolvedLowConfidence = !clue.highConfidence &&
            clue.artist.isBlank() &&
            clue.pid.isBlank() &&
            clue.originalSourceUrl.isBlank()
        if (isUnresolvedMd5 || isUnresolvedLowConfidence) return true
        return false
    }

    fun sourceMethodLabel(sourceMethod: String): String = when (sourceMethod) {
        "filename" -> "文件名直达"
        "relay" -> "服务端中转"
        "ai_stage1" -> "AI快筛"
        "ai_stage2" -> "AI深搜"
        "bookmark" -> "手动收藏"
        "web_nav" -> "网页跳转识别"
        "web_saucenao" -> "SauceNAO抓取"
        "web_ascii2d" -> "Ascii2d抓取"
        "web_tracemoe" -> "Trace.moe抓取"
        "web_soutubot" -> "搜图Bot抓取"
        "web_animetrace" -> "AnimeTrace抓取"
        "web_google_lens" -> "Google识图抓取"
        "web_yandex" -> "Yandex抓取"
        "web_iqdb" -> "IQDB抓取"
        "web_iqdb_3d" -> "3D IQDB抓取"
        "web_ehentai" -> "E-Hentai抓取"
        "web_copyseeker" -> "Copyseeker抓取"
        "web_baidu_image" -> "百度识图抓取"
        "web_bing_visual" -> "必应识图抓取"
        else -> if (sourceMethod.startsWith("web_")) "网页抓取" else sourceMethod
    }

    private fun decodeJsResultJson(raw: String): String {
        val trimmed = raw.trim()
        if (trimmed.isEmpty() || trimmed == "null" || trimmed == "\"\"") return ""
        return if (trimmed.startsWith("\"") && trimmed.endsWith("\"")) {
            runCatching { Json.decodeFromString<String>(trimmed) }.getOrDefault("")
        } else {
            trimmed
        }
    }

    private fun parseQueryParams(rawQuery: String): Map<String, String> {
        val result = linkedMapOf<String, String>()
        for (pair in rawQuery.split('&')) {
            val idx = pair.indexOf('=')
            if (idx <= 0) continue
            val k = pair.substring(0, idx)
            val v = pair.substring(idx + 1)
            val decodedKey = runCatching { URLDecoder.decode(k, Charsets.UTF_8.name()) }.getOrDefault(k)
            val decodedVal = runCatching { URLDecoder.decode(v, Charsets.UTF_8.name()) }.getOrDefault(v)
            result[decodedKey.lowercase()] = decodedVal
        }
        return result
    }

    private fun isSearchEngineSelfUrl(url: String): Boolean {
        val uri = runCatching { URI(url) }.getOrNull() ?: return true
        val host = uri.host?.lowercase().orEmpty()
        val path = uri.path?.lowercase().orEmpty()
        return when {
            host.isEmpty() -> true
            host == "saucenao.com" || host.endsWith(".saucenao.com") -> true
            host == "ascii2d.net" || host.endsWith(".ascii2d.net") -> true
            host == "lens.google.com" -> true
            host.endsWith("google.com") && (
                path.startsWith("/search") ||
                    path.startsWith("/imghp") ||
                    path.startsWith("/imgres") ||
                    path.startsWith("/url")
                ) -> true
            host == "accounts.google.com" -> true
            host.contains("yandex.") && path.startsWith("/images") -> true
            host == "trace.moe" || host.endsWith(".trace.moe") -> true
            host == "soutubot.moe" || host.endsWith(".soutubot.moe") -> true
            host == "animetrace.com" || host.endsWith(".animetrace.com") -> true
            host == "iqdb.org" || host.endsWith(".iqdb.org") -> true
            host == "copyseeker.net" || host.endsWith(".copyseeker.net") -> true
            host == "graph.baidu.com" -> true
            host.endsWith("bing.com") && (path.startsWith("/visualsearch") || path.startsWith("/images/")) -> true
            (host == "e-hentai.org" || host == "exhentai.org") && !EHENTAI_RE.containsMatchIn(url) -> true
            else -> false
        }
    }

    private fun inferHostPlatform(url: String): String {
        val host = runCatching { URI(url).host?.lowercase().orEmpty() }.getOrDefault("")
            .removePrefix("www.")
        return when {
            host.contains("pixiv") -> "Pixiv"
            host.contains("safebooru") -> "Safebooru"
            host.contains("danbooru") -> "Danbooru"
            host.contains("yande.re") -> "Yande.re"
            host.contains("konachan") -> "Konachan"
            host.contains("gelbooru") -> "Gelbooru"
            host == "x.com" || host == "twitter.com" -> "X/Twitter"
            host.contains("bilibili") -> "Bilibili"
            host.contains("weibo") -> "微博"
            else -> host
        }
    }
}
