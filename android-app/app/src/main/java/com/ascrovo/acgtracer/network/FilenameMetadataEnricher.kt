package com.ascrovo.acgtracer.network

import com.ascrovo.acgtracer.util.FilenameClue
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
import java.util.concurrent.TimeUnit

/**
 * Lightweight online metadata enricher for filename matches (Pixiv PID / Danbooru post / 32-hex MD5).
 * Fetches small JSON metadata only without uploading any image bytes.
 */
object FilenameMetadataEnricher {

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

        runCatching {
            if (clue.md5.isNotBlank()) {
                val md5Urls = listOf(
                    "https://safebooru.donmai.us/posts.json?tags=md5:${clue.md5}&limit=1",
                    "https://danbooru.donmai.us/posts.json?tags=md5:${clue.md5}&limit=1",
                )
                for (url in md5Urls) {
                    val body = fetchText(url) ?: continue
                    val enriched = applyDanbooruPostJson(clue, body, isMd5Lookup = true)
                    if (enriched != null) return@withContext enriched
                }
            }

            if (clue.platform == "Pixiv" && clue.pid.isNotBlank() && clue.artist.isBlank()) {
                val pixivIndexUrls = listOf(
                    "https://safebooru.donmai.us/posts.json?tags=pixiv:${clue.pid}&limit=1",
                    "https://danbooru.donmai.us/posts.json?tags=pixiv:${clue.pid}&limit=1",
                )
                for (url in pixivIndexUrls) {
                    val body = fetchText(url) ?: continue
                    val enriched = applyDanbooruPostJson(clue, body, isMd5Lookup = false)
                    if (enriched != null) return@withContext enriched
                }

                val ajaxBody = fetchText(
                    url = "https://www.pixiv.net/ajax/illust/${clue.pid}",
                    referer = "https://www.pixiv.net/",
                )
                if (ajaxBody != null) {
                    val enriched = applyPixivAjaxJson(clue, ajaxBody)
                    if (enriched != null) return@withContext enriched
                }
            }

            if (clue.platform == "Danbooru" && clue.pid.isNotBlank() && clue.artist.isBlank()) {
                val body = fetchText("https://danbooru.donmai.us/posts/${clue.pid}.json")
                if (body != null) {
                    val enriched = applyDanbooruPostJson(clue, body, isMd5Lookup = false)
                    if (enriched != null) return@withContext enriched
                }
            }
        }

        clue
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

    fun applyDanbooruPostJson(
        clue: FilenameClue,
        jsonBody: String,
        isMd5Lookup: Boolean,
    ): FilenameClue? {
        val root = runCatching { Json.parseToJsonElement(jsonBody) }.getOrNull() ?: return null
        val post = when (root) {
            is JsonArray -> root.firstOrNull() as? JsonObject
            is JsonObject -> root
            else -> null
        } ?: return null

        val postId = post.str("id")
        val pixivId = post.str("pixiv_id")
        val artist = formatTagList(post.str("tag_string_artist")).ifBlank { clue.artist }
        val character = formatTagList(post.str("tag_string_character")).ifBlank { clue.character }
        val work = formatTagList(post.str("tag_string_copyright")).ifBlank { clue.work }
        val rawSource = post.str("source")

        if (isMd5Lookup) {
            val postUrl = if (postId.isNotBlank()) "https://danbooru.donmai.us/posts/$postId" else clue.postUrl
            val resolvedSource = rawSource.ifBlank {
                if (pixivId.isNotBlank()) "https://www.pixiv.net/artworks/$pixivId" else postUrl
            }
            return clue.copy(
                platform = if (clue.platform == "MD5") "Danbooru" else clue.platform,
                pid = pixivId.ifBlank { postId }.ifBlank { clue.pid },
                artist = artist,
                title = clue.title.ifBlank { if (postId.isNotBlank()) "Danbooru #$postId" else clue.title },
                work = work,
                character = character,
                sourceUrl = resolvedSource,
                postUrl = postUrl,
                note = "${clue.note} (已通过 Danbooru MD5 补全元数据)",
                highConfidence = true,
                enriched = true,
            )
        }

        if (artist.isBlank() && character.isBlank() && work.isBlank()) {
            return null
        }

        return clue.copy(
            artist = artist,
            work = work,
            character = character,
            highConfidence = true,
            enriched = true,
            note = "${clue.note} (已补全画师/角色)",
        )
    }

    fun applyPixivAjaxJson(clue: FilenameClue, jsonBody: String): FilenameClue? {
        val root = runCatching { Json.parseToJsonElement(jsonBody) as? JsonObject }.getOrNull() ?: return null
        val isError = (root["error"] as? JsonPrimitive)?.booleanOrNull == true
        if (isError) return null
        val body = root["body"] as? JsonObject ?: return null

        val userName = body.str("userName")
        val illustTitle = body.str("illustTitle")
        if (userName.isBlank() && illustTitle.isBlank()) return null

        return clue.copy(
            artist = userName.ifBlank { clue.artist },
            title = illustTitle.ifBlank { clue.title },
            highConfidence = true,
            enriched = true,
            note = "${clue.note} (已从 Pixiv 补全画师与标题)",
        )
    }

    private fun JsonObject.str(key: String): String =
        (this[key] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull?.trim().orEmpty()

    private fun formatTagList(raw: String): String =
        raw.trim().split(Regex("""\s+""")).filter { it.isNotBlank() }.joinToString(", ")
}
