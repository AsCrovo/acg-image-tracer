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
        }

        current
    }

    private fun fetchText(url: String, referer: String? = null): String? {
        val builder = Request.Builder()
            .url(url)
            .header(
                "User-Agent",
                "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Mobile Safari/537.36",
            )
            .header("Accept", "application/json")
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

    fun canonicalizeDanbooruSource(rawSource: String, pixivId: String = ""): CanonicalOriginSource {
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
            val host = runCatching { URI(src).host?.lowercase().orEmpty() }.getOrDefault("")
            val isBooruSelf = host.endsWith("donmai.us")
            if (!isBooruSelf) {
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
            hasNewOrigin -> "已提取 Danbooru 原始出处"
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
