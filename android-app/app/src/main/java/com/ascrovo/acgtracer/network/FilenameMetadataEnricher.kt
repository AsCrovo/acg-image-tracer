package com.ascrovo.acgtracer.network

import com.ascrovo.acgtracer.util.FilenameClue
import com.ascrovo.acgtracer.util.WebResultExtractor
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import okhttp3.OkHttpClient
import okhttp3.Request
import java.net.URI
import java.net.URLDecoder
import java.util.concurrent.TimeUnit

data class CanonicalOriginSource(
    val url: String = "",
    val platform: String = "",
    val pid: String = "",
    val authorId: String = "",
)

data class DanbooruOriginInfo(
    val postId: String = "",
    val postUrl: String = "",
    val originalSourceUrl: String = "",
    val originalPlatform: String = "",
    val pid: String = "",
    val authorId: String = "",
    val artist: String = "",
    val work: String = "",
    val character: String = "",
)

/**
 * Lightweight online metadata enricher for filename matches & Danbooru posts
 * (Pixiv PID / userId, Danbooru -> original X/Pixiv source URL, and 32-hex MD5).
 * Fetches small JSON metadata only without uploading any image bytes.
 */
object FilenameMetadataEnricher {

    private val X_WEB_STATUS_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/i/web/status/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_STATUS_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})/status/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_PROFILE_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})(?:[/?#]|$)""",
        RegexOption.IGNORE_CASE,
    )
    private val RESERVED_X_SEGMENTS = setOf("i", "home", "search", "explore", "intent", "hashtag", "settings")

    private val DANBOORU_POST_URL_RE = Regex(
        """https?://((?:danbooru|safebooru)\.donmai\.us)/posts/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val LI_BLOCK_RE = Regex(
        """<li\b([^>]*)>(.*?)</li>""",
        setOf(RegexOption.IGNORE_CASE, RegexOption.DOT_MATCHES_ALL),
    )
    private val HREF_ATTR_RE = Regex(
        """href\s*=\s*["']([^"']*)["']""",
        RegexOption.IGNORE_CASE,
    )
    private val TAGS_QUERY_RE = Regex(
        """[?&]tags=([^&"'>]+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PLAIN_URL_RE = Regex(
        """https?://[^\s<>"']+""",
        RegexOption.IGNORE_CASE,
    )
    private val HTML_BREAK_TAG_RE = Regex(
        """(?i)<\s*(?:br|/p|/li|/div|/tr)\s*/?>""",
    )
    private val HTML_TAG_RE = Regex("""<[^>]*>""")
    private val NUMERIC_ENTITY_RE = Regex("""&#([0-9]+|[xX][0-9A-Fa-f]+);""")

    private val BOORU_SELF_HOSTS = listOf(
        "donmai.us",
        "gelbooru.com",
        "yande.re",
        "konachan.com",
        "konachan.net",
    )

    private val client: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(7, TimeUnit.SECONDS)
            .readTimeout(7, TimeUnit.SECONDS)
            .callTimeout(9, TimeUnit.SECONDS)
            .followRedirects(true)
            .build()
    }

    suspend fun enrich(clue: FilenameClue): FilenameClue = withContext(Dispatchers.IO) {
        if (!clue.matched) return@withContext clue

        var current = clue
        runCatching {
            if (current.md5.isNotBlank()) {
                val md5Urls = listOf(
                    "https://safebooru.donmai.us/posts.json?tags=md5:${current.md5}&limit=1",
                    "https://danbooru.donmai.us/posts.json?tags=md5:${current.md5}&limit=1",
                )
                for (url in md5Urls) {
                    val fallbackHost = if (url.contains("safebooru")) "safebooru.donmai.us" else "danbooru.donmai.us"
                    val body = fetchText(url) ?: continue
                    val enriched = applyDanbooruPostJson(current, body, isMd5Lookup = true, fallbackHost = fallbackHost)
                    if (enriched != null) {
                        current = enriched
                        break
                    }
                }
                val resolvedPixivPid = current.pid.takeIf {
                    (current.originalPlatform == "Pixiv" || current.primaryUrl.contains("pixiv.net", ignoreCase = true)) &&
                        it.all { ch -> ch.isDigit() }
                }.orEmpty()
                if (resolvedPixivPid.isNotBlank() && current.authorId.isBlank()) {
                    val ajaxBody = fetchText(
                        url = "https://www.pixiv.net/ajax/illust/$resolvedPixivPid",
                        referer = "https://www.pixiv.net/",
                    )
                    if (ajaxBody != null) {
                        current = applyPixivAjaxJson(current, ajaxBody) ?: current
                    }
                }
                if (current !== clue) return@withContext current
            }

            if (current.platform == "Pixiv" && current.pid.isNotBlank()) {
                if (current.artist.isBlank() || current.work.isBlank() || current.character.isBlank()) {
                    val pixivIndexUrls = listOf(
                        "https://safebooru.donmai.us/posts.json?tags=pixiv:${current.pid}&limit=1",
                        "https://danbooru.donmai.us/posts.json?tags=pixiv:${current.pid}&limit=1",
                    )
                    for (url in pixivIndexUrls) {
                        val fallbackHost = if (url.contains("safebooru")) "safebooru.donmai.us" else "danbooru.donmai.us"
                        val body = fetchText(url) ?: continue
                        val enriched = applyDanbooruPostJson(current, body, isMd5Lookup = false, fallbackHost = fallbackHost)
                        if (enriched != null) {
                            current = enriched
                            break
                        }
                    }
                }
                if (current.authorId.isBlank() || current.artist.isBlank() || current.title.startsWith("Pixiv #")) {
                    val ajaxBody = fetchText(
                        url = "https://www.pixiv.net/ajax/illust/${current.pid}",
                        referer = "https://www.pixiv.net/",
                    )
                    if (ajaxBody != null) {
                        current = applyPixivAjaxJson(current, ajaxBody) ?: current
                    }
                }
                return@withContext current
            }

            if ((current.platform == "Danbooru" || current.platform == "Safebooru") && current.pid.isNotBlank()) {
                val hosts = if (current.platform == "Safebooru") {
                    listOf("safebooru.donmai.us", "danbooru.donmai.us")
                } else {
                    listOf("danbooru.donmai.us", "safebooru.donmai.us")
                }
                for (host in hosts) {
                    val body = fetchText("https://$host/posts/${current.pid}.json") ?: continue
                    val enriched = applyDanbooruPostJson(current, body, isMd5Lookup = false, fallbackHost = host)
                    if (enriched != null) {
                        current = enriched
                        break
                    }
                }
                if (current.originalPlatform == "Pixiv" &&
                    current.pid.isNotBlank() &&
                    current.pid.all { it.isDigit() } &&
                    (current.authorId.isBlank() || current.artist.isBlank())
                ) {
                    val ajaxBody = fetchText(
                        url = "https://www.pixiv.net/ajax/illust/${current.pid}",
                        referer = "https://www.pixiv.net/",
                    )
                    if (ajaxBody != null) {
                        current = applyPixivAjaxJson(current, ajaxBody) ?: current
                    }
                }
                return@withContext current
            }

            if (current.platform == "Gelbooru" && current.pid.isNotBlank()) {
                val postUrl = "https://gelbooru.com/index.php?page=post&s=view&id=${current.pid}"
                val html = fetchText(
                    url = postUrl,
                    referer = "https://gelbooru.com/",
                    accept = "text/html,application/xhtml+xml",
                )
                if (html != null) {
                    val origin = parseGelbooruPostHtml(html, current.pid)
                    if (origin != null) {
                        current = applyBooruOriginInfo(
                            clue = current,
                            origin = origin,
                            isMd5Lookup = false,
                            sourceSiteLabel = "Gelbooru",
                        ) ?: current
                    }
                }
                current = followOriginToSocial(current)
                return@withContext current
            }

            if (current.platform in setOf("Yande.re", "Konachan") && current.pid.isNotBlank()) {
                val host = if (current.platform == "Konachan") "konachan.com" else "yande.re"
                val body = fetchText("https://$host/post.json?tags=id:${current.pid}")
                if (body != null) {
                    val origin = parseMoebooruPostJson(body, host)
                    if (origin != null) {
                        current = applyBooruOriginInfo(
                            clue = current,
                            origin = origin,
                            isMd5Lookup = false,
                            sourceSiteLabel = current.platform,
                        ) ?: current
                    }
                }
                current = followOriginToSocial(current)
                return@withContext current
            }
        }

        current
    }

    /**
     * Follows a booru-resolved origin one hop further: Danbooru/Safebooru posts are
     * re-read for the underlying X/Twitter or Pixiv source, and Pixiv origins get
     * their author resolved via the Pixiv Ajax endpoint.
     */
    private suspend fun followOriginToSocial(clue: FilenameClue): FilenameClue {
        var current = clue
        val danbooruHop = DANBOORU_POST_URL_RE.find(current.originalSourceUrl)
        if (danbooruHop != null) {
            val host = danbooruHop.groupValues[1].lowercase()
            val hopPostId = danbooruHop.groupValues[2]
            val hopBody = fetchText("https://$host/posts/$hopPostId.json")
            if (hopBody != null) {
                current = applyDanbooruPostJson(current, hopBody, isMd5Lookup = false, fallbackHost = host)
                    ?: current
            }
        }
        val pixivPid = current.pid.takeIf {
            current.originalPlatform == "Pixiv" && it.isNotBlank() && it.all { ch -> ch.isDigit() }
        }.orEmpty()
        if (pixivPid.isNotBlank() && (current.authorId.isBlank() || current.artist.isBlank())) {
            val ajaxBody = fetchText(
                url = "https://www.pixiv.net/ajax/illust/$pixivPid",
                referer = "https://www.pixiv.net/",
            )
            if (ajaxBody != null) {
                current = applyPixivAjaxJson(current, ajaxBody) ?: current
            }
        }
        return current
    }

    private fun fetchText(
        url: String,
        referer: String? = null,
        accept: String = "application/json",
    ): String? {
        val builder = Request.Builder()
            .url(url)
            .header(
                "User-Agent",
                "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36",
            )
            .header("Accept", accept)
        if (!referer.isNullOrBlank()) {
            builder.header("Referer", referer)
        }
        return runCatching {
            client.newCall(builder.build()).execute().use { resp ->
                if (!resp.isSuccessful) return null
                resp.body?.string()
            }
        }.getOrNull()
    }

    /**
     * Hosts that count as "the same booru" for self-link exclusion. A Moebooru post on
     * konachan.com may legitimately name konachan.net as its source, so those two share a family.
     */
    private fun booruFamily(host: String): List<String> {
        val low = host.trim().lowercase()
            .removePrefix("https://")
            .removePrefix("http://")
            .trimEnd('/')
        if (low.isEmpty()) return BOORU_SELF_HOSTS
        return when {
            low.endsWith("donmai.us") -> listOf("donmai.us")
            low.endsWith("konachan.com") || low.endsWith("konachan.net") ->
                listOf("konachan.com", "konachan.net")
            else -> listOf(low)
        }
    }

    fun isBooruSelfLink(rawSource: String, selfHost: String = ""): Boolean {
        val host = runCatching { URI(rawSource.trim()).host?.lowercase().orEmpty() }.getOrDefault("")
        if (host.isEmpty()) return false
        return booruFamily(selfHost).any { host == it || host.endsWith(".$it") }
    }

    fun canonicalizeDanbooruSource(
        rawSource: String,
        pixivId: String = "",
        selfHost: String = "",
    ): CanonicalOriginSource {
        val src = rawSource.trim()
        val cleanPixivId = pixivId.trim()

        X_WEB_STATUS_RE.find(src)?.let { m ->
            val tweetId = m.groupValues[1]
            return CanonicalOriginSource(
                url = "https://x.com/i/status/$tweetId",
                platform = "X/Twitter",
                pid = tweetId,
            )
        }

        X_STATUS_RE.find(src)?.let { m ->
            val handle = m.groupValues[1]
            val tweetId = m.groupValues[2]
            val authorId = if (handle.equals("i", ignoreCase = true)) "" else handle
            return CanonicalOriginSource(
                url = "https://x.com/$handle/status/$tweetId",
                platform = "X/Twitter",
                pid = tweetId,
                authorId = authorId,
            )
        }

        if (cleanPixivId.isNotBlank() && cleanPixivId.all { it.isDigit() }) {
            return CanonicalOriginSource(
                url = "https://www.pixiv.net/artworks/$cleanPixivId",
                platform = "Pixiv",
                pid = cleanPixivId,
            )
        }

        if (src.startsWith("http://", ignoreCase = true) || src.startsWith("https://", ignoreCase = true)) {
            // Only a link back to the *same* booru is dropped. A Gelbooru post whose Source
            // is a Danbooru post must survive so the one-hop follow can reach X/Pixiv.
            if (!isBooruSelfLink(src, selfHost)) {
                val parsed = WebResultExtractor.parseSourceLink(src)
                if (parsed != null && parsed.isArtworkPage) {
                    return CanonicalOriginSource(
                        url = parsed.canonicalUrl,
                        platform = parsed.platform,
                        pid = parsed.pid,
                        authorId = parsed.authorIdHint,
                    )
                }
                X_PROFILE_RE.find(src)?.let { m ->
                    val handle = m.groupValues[1]
                    if (handle.lowercase() !in RESERVED_X_SEGMENTS) {
                        return CanonicalOriginSource(
                            url = "https://x.com/$handle",
                            platform = "X/Twitter",
                            authorId = handle,
                        )
                    }
                }
                return CanonicalOriginSource(
                    url = src,
                    platform = parsed?.platform.orEmpty(),
                    pid = parsed?.pid.orEmpty(),
                    authorId = parsed?.authorIdHint.orEmpty(),
                )
            }
        }

        return CanonicalOriginSource()
    }

    fun parseDanbooruPostJson(
        jsonBody: String,
        fallbackHost: String = "danbooru.donmai.us",
    ): DanbooruOriginInfo? {
        val root = runCatching { Json.parseToJsonElement(jsonBody) }.getOrNull() ?: return null
        val post = when (root) {
            is JsonArray -> root.firstOrNull() as? JsonObject
            is JsonObject -> root
            else -> null
        } ?: return null

        val postId = post.str("id")
        val pixivId = post.str("pixiv_id")
        val artist = formatTagList(post.str("tag_string_artist"))
        val character = formatTagList(post.str("tag_string_character"))
        val work = formatTagList(post.str("tag_string_copyright"))
        val rawSource = post.str("source")
        val postUrl = if (postId.isNotBlank()) "https://$fallbackHost/posts/$postId" else ""
        val origin = canonicalizeDanbooruSource(rawSource, pixivId)

        return DanbooruOriginInfo(
            postId = postId,
            postUrl = postUrl,
            originalSourceUrl = origin.url,
            originalPlatform = origin.platform,
            pid = origin.pid,
            authorId = origin.authorId,
            artist = artist,
            work = work,
            character = character,
        )
    }

    fun applyDanbooruPostJson(
        clue: FilenameClue,
        jsonBody: String,
        isMd5Lookup: Boolean,
        fallbackHost: String = "danbooru.donmai.us",
    ): FilenameClue? {
        val origin = parseDanbooruPostJson(jsonBody, fallbackHost = fallbackHost) ?: return null
        return applyBooruOriginInfo(
            clue = clue,
            origin = origin,
            isMd5Lookup = isMd5Lookup,
            sourceSiteLabel = "Danbooru",
        )
    }

    /**
     * Shared merge logic for every booru flavour (Danbooru/Safebooru JSON, Gelbooru HTML,
     * Moebooru JSON). Keeps the historic Danbooru semantics while letting each caller name
     * itself in the enrichment note.
     */
    fun applyBooruOriginInfo(
        clue: FilenameClue,
        origin: DanbooruOriginInfo,
        isMd5Lookup: Boolean,
        sourceSiteLabel: String = "Danbooru",
    ): FilenameClue? {
        val siteLabel = sourceSiteLabel.trim().ifBlank { "Danbooru" }
        val artist = origin.artist.ifBlank { clue.artist }
        val character = origin.character.ifBlank { clue.character }
        val work = origin.work.ifBlank { clue.work }

        if (isMd5Lookup) {
            val postUrl = origin.postUrl.ifBlank { clue.postUrl }
            val resolvedSource = origin.originalSourceUrl.ifBlank { postUrl }
            return clue.copy(
                platform = if (clue.platform == "MD5") "Danbooru" else clue.platform,
                pid = origin.pid.ifBlank { origin.postId }.ifBlank { clue.pid },
                artist = artist,
                authorId = origin.authorId.ifBlank { clue.authorId },
                title = clue.title.ifBlank { if (origin.postId.isNotBlank()) "Danbooru #${origin.postId}" else clue.title },
                work = work,
                character = character,
                sourceUrl = resolvedSource,
                postUrl = postUrl,
                originalSourceUrl = origin.originalSourceUrl.ifBlank { clue.originalSourceUrl },
                originalPlatform = origin.originalPlatform.ifBlank { clue.originalPlatform },
                note = buildEnrichedNote(
                    baseNote = clue.note,
                    addition = if (origin.originalPlatform.isNotBlank()) {
                        "已通过 Danbooru MD5 补全并提取 ${origin.originalPlatform} 原始出处"
                    } else {
                        "已通过 Danbooru MD5 补全元数据"
                    },
                ),
                highConfidence = true,
                enriched = true,
            )
        }

        val hasNewOrigin = origin.originalSourceUrl.isNotBlank() && origin.originalSourceUrl != clue.originalSourceUrl
        val hasMeta = origin.artist.isNotBlank() || origin.character.isNotBlank() || origin.work.isNotBlank()
        if (!hasNewOrigin && !hasMeta) {
            return null
        }

        val resolvedOriginalUrl = origin.originalSourceUrl.ifBlank { clue.originalSourceUrl }
        val resolvedOriginalPlatform = origin.originalPlatform.ifBlank { clue.originalPlatform }
        val resolvedPid = if (origin.originalPlatform in setOf("Pixiv", "X/Twitter") && origin.pid.isNotBlank()) {
            origin.pid
        } else {
            clue.pid.ifBlank { origin.pid }
        }
        val resolvedPostUrl = if (clue.platform == "Pixiv") {
            clue.postUrl.ifBlank { origin.postUrl }
        } else {
            origin.postUrl.ifBlank { clue.postUrl }
        }
        val noteSuffix = when {
            hasNewOrigin && resolvedOriginalPlatform.isNotBlank() -> "已提取 $resolvedOriginalPlatform 原始出处"
            hasNewOrigin -> "已提取 $siteLabel 原始出处"
            else -> "已补全画师/角色"
        }

        return clue.copy(
            pid = resolvedPid,
            artist = clue.artist.ifBlank { origin.artist },
            authorId = origin.authorId.ifBlank { clue.authorId },
            work = work,
            character = character,
            postUrl = resolvedPostUrl,
            originalSourceUrl = resolvedOriginalUrl,
            originalPlatform = resolvedOriginalPlatform,
            highConfidence = true,
            enriched = true,
            note = buildEnrichedNote(clue.note, noteSuffix),
        )
    }

    /**
     * Parses a Gelbooru post page (`index.php?page=post&s=view&id=<id>`).
     * Gelbooru's DAPI JSON needs an API key (HTTP 401 without one) while the public
     * HTML post page is open, so the source/tags are scraped from the DOM instead.
     */
    fun parseGelbooruPostHtml(htmlBody: String, postId: String = ""): DanbooruOriginInfo? {
        val html = htmlBody.trim()
        if (html.isEmpty()) return null

        var rawSource = ""
        var artist = ""
        var work = ""
        var character = ""

        for (match in LI_BLOCK_RE.findAll(html)) {
            val attrs = match.groupValues[1]
            val inner = match.groupValues[2]
            val lowerAttrs = attrs.lowercase()
            if (rawSource.isBlank() && lowerAttrs.contains("tag-type-source")) {
                rawSource = extractGelbooruSourceUrl(inner)
            }
            if (lowerAttrs.contains("tag-type-artist")) {
                artist = mergeTagNames(artist, gelbooruTagNames(inner, attrs))
            }
            if (lowerAttrs.contains("tag-type-copyright")) {
                work = mergeTagNames(work, gelbooruTagNames(inner, attrs))
            }
            if (lowerAttrs.contains("tag-type-character")) {
                character = mergeTagNames(character, gelbooruTagNames(inner, attrs))
            }
        }

        if (rawSource.isBlank()) {
            rawSource = extractGelbooruSourceUrl(html)
        }

        val origin = canonicalizeDanbooruSource(rawSource, selfHost = "gelbooru.com")
        val postUrl = postId.trim().takeIf { it.isNotEmpty() && it.all { ch -> ch.isDigit() } }
            ?.let { "https://gelbooru.com/index.php?page=post&s=view&id=$it" }
            .orEmpty()
        if (origin.url.isBlank() && artist.isBlank() && work.isBlank() &&
            character.isBlank() && origin.platform.isBlank()
        ) {
            return null
        }
        return DanbooruOriginInfo(
            postId = postId.trim(),
            postUrl = postUrl,
            originalSourceUrl = origin.url,
            originalPlatform = origin.platform,
            pid = origin.pid,
            authorId = origin.authorId,
            artist = artist,
            work = work,
            character = character,
        )
    }

    private fun extractGelbooruSourceUrl(innerHtml: String): String {
        for (m in HREF_ATTR_RE.findAll(innerHtml)) {
            val href = decodeHtmlEntities(m.groupValues[1]).trim()
            if (href.startsWith("http://", ignoreCase = true) ||
                href.startsWith("https://", ignoreCase = true)
            ) {
                return stripTrailingUrlPunctuation(href)
            }
        }
        val text = htmlToPlainText(innerHtml)
        for (m in PLAIN_URL_RE.findAll(text)) {
            val candidate = stripTrailingUrlPunctuation(decodeHtmlEntities(m.value).trim())
            if (candidate.isNotEmpty()) return candidate
        }
        return ""
    }

    private fun gelbooruTagNames(innerHtml: String, attrs: String = ""): String {
        val names = mutableListOf<String>()
        for (m in HREF_ATTR_RE.findAll(innerHtml)) {
            val href = decodeHtmlEntities(m.groupValues[1])
            val tag = TAGS_QUERY_RE.find(href)?.groupValues?.getOrNull(1).orEmpty()
            if (tag.isNotBlank()) {
                names += decodeTagQueryValue(tag)
            }
        }
        if (names.isEmpty()) {
            val attrTag = TAGS_QUERY_RE.find(attrs)?.groupValues?.getOrNull(1).orEmpty()
            if (attrTag.isNotBlank()) names += decodeTagQueryValue(attrTag)
        }
        return names.filter { it.isNotBlank() }.distinct().joinToString(", ")
    }

    private fun mergeTagNames(existing: String, incoming: String): String {
        if (incoming.isBlank()) return existing
        if (existing.isBlank()) return incoming
        val merged = (existing.split(",").map { it.trim() } + incoming.split(",").map { it.trim() })
            .filter { it.isNotEmpty() }
            .distinct()
        return merged.joinToString(", ")
    }

    private fun decodeTagQueryValue(raw: String): String {
        val plusDecoded = raw.replace('+', ' ')
        return runCatching { URLDecoder.decode(plusDecoded, Charsets.UTF_8.name()) }
            .getOrDefault(plusDecoded)
            .trim()
    }

    private fun htmlToPlainText(rawHtml: String): String {
        val withBreaks = HTML_BREAK_TAG_RE.replace(rawHtml, "\n")
        return decodeHtmlEntities(HTML_TAG_RE.replace(withBreaks, " ")).replace('\u00A0', ' ')
    }

    private fun stripTrailingUrlPunctuation(url: String): String =
        url.trimEnd('.', ',', ';', ')', ']', '}', '"', '\'', '。', '，', '）', '、')

    fun decodeHtmlEntities(raw: String): String {
        if (raw.isEmpty() || (!raw.contains('&') && !raw.contains("&#"))) return raw
        var out = raw
        out = out.replace("&lt;", "<")
            .replace("&gt;", ">")
            .replace("&quot;", "\"")
            .replace("&#39;", "'")
            .replace("&#x27;", "'")
            .replace("&apos;", "'")
            .replace("&nbsp;", " ")
            .replace("&amp;", "&")
        NUMERIC_ENTITY_RE.findAll(out).forEach { m ->
            val code = m.groupValues[1].let { body ->
                if (body.startsWith("x") || body.startsWith("X")) {
                    body.drop(1).toIntOrNull(16)
                } else {
                    body.toIntOrNull()
                }
            }
            if (code != null && code in 0x20..0x10FFFF) {
                out = out.replace(m.value, String(Character.toChars(code)))
            }
        }
        return out
    }

    /**
     * Parses a Moebooru post list from `https://<host>/post.json?tags=id:<id>`.
     */
    fun parseMoebooruPostJson(jsonBody: String, host: String): DanbooruOriginInfo? {
        val cleanHost = host.trim().lowercase().removePrefix("https://").removePrefix("http://").trimEnd('/')
        if (cleanHost.isEmpty()) return null
        val root = runCatching { Json.parseToJsonElement(jsonBody) }.getOrNull() ?: return null
        val post = when (root) {
            is JsonArray -> root.firstOrNull() as? JsonObject
            is JsonObject -> root
            else -> null
        } ?: return null

        val postId = post.str("id")
        val rawSource = post.str("source")
        val rawTags = post.str("tags")
        val artist = extractTagValue(rawTags, "artist")
        val work = extractTagValue(rawTags, "copyright")
        val character = extractTagValue(rawTags, "character")
        val origin = canonicalizeDanbooruSource(rawSource, selfHost = cleanHost)
        val postUrl = if (postId.isNotBlank()) "https://$cleanHost/post/show/$postId" else ""

        if (origin.url.isBlank() && artist.isBlank() && work.isBlank() &&
            character.isBlank() && postId.isBlank()
        ) {
            return null
        }
        return DanbooruOriginInfo(
            postId = postId,
            postUrl = postUrl,
            originalSourceUrl = origin.url,
            originalPlatform = origin.platform,
            pid = origin.pid,
            authorId = origin.authorId,
            artist = artist,
            work = work,
            character = character,
        )
    }

    private fun extractTagValue(rawTags: String, namespace: String): String {
        if (rawTags.isBlank()) return ""
        val prefix = "$namespace:"
        return rawTags.trim()
            .split(Regex("""\s+"""))
            .filter { it.startsWith(prefix, ignoreCase = true) }
            .map { it.substring(prefix.length).trim() }
            .filter { it.isNotEmpty() }
            .joinToString(", ")
    }

    fun applyPixivAjaxJson(clue: FilenameClue, jsonBody: String): FilenameClue? {
        val root = runCatching { Json.parseToJsonElement(jsonBody) as? JsonObject }.getOrNull() ?: return null
        val isError = (root["error"] as? JsonPrimitive)?.booleanOrNull == true
        if (isError) return null
        val body = root["body"] as? JsonObject ?: return null

        val userId = body.str("userId")
        val userName = body.str("userName")
        val illustTitle = body.str("illustTitle")
        if (userId.isBlank() && userName.isBlank() && illustTitle.isBlank()) return null

        val cleanCurrentTitle = clue.title.takeUnless { it.startsWith("Pixiv #") }.orEmpty()
        return clue.copy(
            artist = userName.ifBlank { clue.artist },
            authorId = userId.ifBlank { clue.authorId },
            title = cleanCurrentTitle.ifBlank { illustTitle }.ifBlank { clue.title },
            highConfidence = true,
            enriched = true,
            note = buildEnrichedNote(clue.note, "已从 Pixiv 补全画师与标题"),
        )
    }

    private fun buildEnrichedNote(baseNote: String, addition: String): String {
        val base = baseNote.trim()
        if (base.isEmpty()) return addition
        if (base.contains(addition)) return base
        return "$base ($addition)"
    }

    private fun JsonObject.str(key: String): String =
        (this[key] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull?.trim().orEmpty()

    private fun formatTagList(raw: String): String =
        raw.trim().split(Regex("""\s+""")).filter { it.isNotBlank() }.joinToString(", ")
}
