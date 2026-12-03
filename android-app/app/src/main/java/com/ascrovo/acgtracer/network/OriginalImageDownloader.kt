package com.ascrovo.acgtracer.network

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonArray
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.TimeUnit

data class HdTarget(
    val platform: String,
    val postId: String,
    val apiUrl: String,
    val sourceUrl: String,
    val pageIndex: Int = 0,
    val referer: String = "",
)

data class ResolvedHdImage(
    val platform: String,
    val postId: String,
    val downloadUrl: String,
    val artist: String = "",
    val referer: String = "",
    val suggestedExtension: String = "png",
)

data class HdDownloadResult(
    val success: Boolean,
    val savedDisplayPath: String = "",
    val savedUri: Uri? = null,
    val errorMessage: String = "",
    val artist: String = "",
    val platform: String = "",
    val bytesWritten: Long = 0L,
)

object OriginalImageDownloader {

    private const val USER_AGENT =
        "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36"

    private val json = Json {
        ignoreUnknownKeys = true
        isLenient = true
    }

    private val httpClient: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .followRedirects(true)
            .followSslRedirects(true)
            .connectTimeout(15, TimeUnit.SECONDS)
            .readTimeout(45, TimeUnit.SECONDS)
            .build()
    }

    private val danbooruRegex = Regex(
        """https?://(danbooru\.donmai\.us|safebooru\.donmai\.us)/posts/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val yandereRegex = Regex(
        """https?://yande\.re/post/show/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val konachanRegex = Regex(
        """https?://konachan\.(?:com|net)/post/show/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val gelbooruRegex = Regex(
        """https?://gelbooru\.com/index\.php\?[^#]*\bid=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val pixivRegex = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val pixivLegacyRegex = Regex(
        """https?://(?:www\.)?pixiv\.net/member_illust\.php\?[^#]*illust_id=(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val pixivPageSuffixRegex = Regex("""_p(\d+)\b""", RegexOption.IGNORE_CASE)

    /**
     * Parses a source artwork URL (Danbooru, Safebooru, Yande.re, Konachan, Gelbooru, Pixiv)
     * into the platform's metadata API target.
     */
    fun parseHdTargetUrl(sourceUrl: String, pageIndex: Int = 0): HdTarget? {
        val url = sourceUrl.trim()
        if (url.isEmpty()) return null

        danbooruRegex.find(url)?.let { m ->
            val host = m.groupValues[1].lowercase()
            val postId = m.groupValues[2]
            return HdTarget(
                platform = if (host.startsWith("safebooru")) "safebooru" else "danbooru",
                postId = postId,
                apiUrl = "https://$host/posts/$postId.json",
                sourceUrl = url,
                referer = "https://$host/posts/$postId",
            )
        }

        yandereRegex.find(url)?.let { m ->
            val postId = m.groupValues[1]
            return HdTarget(
                platform = "yandere",
                postId = postId,
                apiUrl = "https://yande.re/post.json?tags=id:$postId",
                sourceUrl = url,
                referer = "https://yande.re/post/show/$postId",
            )
        }

        konachanRegex.find(url)?.let { m ->
            val postId = m.groupValues[1]
            val domain = if (url.contains("konachan.net", ignoreCase = true)) "konachan.net" else "konachan.com"
            return HdTarget(
                platform = "konachan",
                postId = postId,
                apiUrl = "https://$domain/post.json?tags=id:$postId",
                sourceUrl = url,
                referer = "https://$domain/post/show/$postId",
            )
        }

        gelbooruRegex.find(url)?.let { m ->
            val postId = m.groupValues[1]
            return HdTarget(
                platform = "gelbooru",
                postId = postId,
                apiUrl = "https://gelbooru.com/index.php?page=dapi&s=post&q=index&json=1&id=$postId",
                sourceUrl = url,
                referer = url,
            )
        }

        (pixivRegex.find(url) ?: pixivLegacyRegex.find(url))?.let { m ->
            val illustId = m.groupValues[1]
            val detectedPage = pixivPageSuffixRegex.find(url)?.groupValues?.getOrNull(1)?.toIntOrNull()
            val targetPage = (detectedPage ?: pageIndex).coerceAtLeast(0)
            return HdTarget(
                platform = "pixiv",
                postId = illustId,
                apiUrl = "https://www.pixiv.net/ajax/illust/$illustId/pages?lang=zh",
                sourceUrl = url,
                pageIndex = targetPage,
                referer = "https://www.pixiv.net/artworks/$illustId",
            )
        }

        return null
    }

    /**
     * Pure JSON extractor for Danbooru / Safebooru `/posts/<id>.json` payloads.
     */
    fun extractDanbooruFileUrl(payload: String): Pair<String, String>? {
        val root = runCatching { json.parseToJsonElement(payload).jsonObject }.getOrNull() ?: return null
        val fileUrl = root["file_url"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: root["large_file_url"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: return null
        val artist = root["tag_string_artist"]?.jsonPrimitive?.contentOrNull.orEmpty().trim()
        return fileUrl to artist
    }

    /**
     * Pure JSON extractor for Moebooru (`yande.re` / `konachan`) `/post.json?tags=id:<id>` payloads.
     */
    fun extractMoebooruFileUrl(payload: String): Pair<String, String>? {
        val arr = runCatching { json.parseToJsonElement(payload).jsonArray }.getOrNull() ?: return null
        val first = arr.firstOrNull()?.jsonObject ?: return null
        val fileUrl = first["file_url"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: first["jpeg_url"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: return null
        val author = first["author"]?.jsonPrimitive?.contentOrNull.orEmpty().trim()
        return fileUrl to author
    }

    /**
     * Pure JSON extractor for Gelbooru `page=dapi&s=post&q=index&json=1&id=<id>` payloads.
     */
    fun extractGelbooruFileUrl(payload: String): Pair<String, String>? {
        val root = runCatching { json.parseToJsonElement(payload) }.getOrNull() ?: return null
        val postObj: JsonObject? = when (root) {
            is JsonObject -> root["post"]?.let { element ->
                when (element) {
                    is JsonArray -> element.firstOrNull()?.jsonObject
                    is JsonObject -> element
                    else -> null
                }
            } ?: root
            is JsonArray -> root.firstOrNull()?.jsonObject
            else -> null
        }
        val fileUrl = postObj?.get("file_url")?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: return null
        return fileUrl to ""
    }

    /**
     * Pure JSON extractor for Pixiv `/ajax/illust/<id>/pages` payloads.
     */
    fun extractPixivOriginalUrl(payload: String, pageIndex: Int = 0): String? {
        val root = runCatching { json.parseToJsonElement(payload).jsonObject }.getOrNull() ?: return null
        val body = root["body"]?.jsonArray ?: return null
        if (body.isEmpty()) return null
        val idx = pageIndex.coerceIn(0, body.lastIndex)
        val urls = body[idx].jsonObject["urls"]?.jsonObject ?: return null
        return urls["original"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
            ?: urls["regular"]?.jsonPrimitive?.contentOrNull?.takeIf { it.startsWith("http") }
    }

    suspend fun resolveHdImage(sourceUrl: String, pageIndex: Int = 0): Result<ResolvedHdImage> =
        withContext(Dispatchers.IO) {
            val target = parseHdTargetUrl(sourceUrl, pageIndex)
                ?: return@withContext Result.failure(
                    IllegalArgumentException("暂不支持直接解析该站点原图，请在浏览器中打开页面保存"),
                )

            runCatching {
                val request = Request.Builder()
                    .url(target.apiUrl)
                    .header("User-Agent", USER_AGENT)
                    .header("Accept", "application/json, text/plain, */*")
                    .apply {
                        if (target.referer.isNotBlank()) {
                            header("Referer", target.referer)
                        }
                    }
                    .build()

                val bodyText = httpClient.newCall(request).execute().use { resp ->
                    if (!resp.isSuccessful) {
                        error("HTTP ${resp.code} 获取原图元数据失败")
                    }
                    resp.body.string()
                }

                val (downloadUrl, artist) = when (target.platform) {
                    "danbooru", "safebooru" -> extractDanbooruFileUrl(bodyText)
                        ?: error("Danbooru 响应中未找到原图地址（可能需要登录权限）")
                    "yandere", "konachan" -> extractMoebooruFileUrl(bodyText)
                        ?: error("${target.platform} 响应中未找到原图地址")
                    "gelbooru" -> extractGelbooruFileUrl(bodyText)
                        ?: error("Gelbooru 响应中未找到原图地址")
                    "pixiv" -> {
                        val orig = extractPixivOriginalUrl(bodyText, target.pageIndex)
                            ?: error("Pixiv 原图解析失败（部分敏感/限制作品需在登录态浏览器下载）")
                        orig to ""
                    }
                    else -> error("不支持的平台: ${target.platform}")
                }

                val ext = inferExtension(downloadUrl)
                ResolvedHdImage(
                    platform = target.platform,
                    postId = target.postId,
                    downloadUrl = downloadUrl,
                    artist = artist,
                    referer = target.referer,
                    suggestedExtension = ext,
                )
            }
        }

    suspend fun downloadToGallery(
        context: Context,
        sourceUrl: String,
        preferredArtist: String = "",
        pageIndex: Int = 0,
    ): HdDownloadResult = withContext(Dispatchers.IO) {
        val resolved = resolveHdImage(sourceUrl, pageIndex).getOrElse { err ->
            return@withContext HdDownloadResult(
                success = false,
                errorMessage = err.message ?: "原图解析失败",
            )
        }

        val finalArtist = preferredArtist.ifBlank { resolved.artist }
        val filename = buildSafeFilename(
            platform = resolved.platform,
            postId = resolved.postId,
            artist = finalArtist,
            ext = resolved.suggestedExtension,
        )

        runCatching {
            val req = Request.Builder()
                .url(resolved.downloadUrl)
                .header("User-Agent", USER_AGENT)
                .apply {
                    val referer = resolved.referer.ifBlank {
                        if (resolved.downloadUrl.contains("pximg.net", ignoreCase = true)) {
                            "https://www.pixiv.net/"
                        } else {
                            ""
                        }
                    }
                    if (referer.isNotBlank()) {
                        header("Referer", referer)
                    }
                }
                .build()

            val bytes = httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    error("下载原图失败 (HTTP ${resp.code})")
                }
                resp.body.bytes()
            }

            if (bytes.isEmpty()) {
                error("下载到的原图数据为空")
            }

            val mimeType = mimeTypeForExtension(resolved.suggestedExtension)
            val saved = writeImageToMediaStore(
                context = context,
                fileName = filename,
                mimeType = mimeType,
                bytes = bytes,
            )

            HdDownloadResult(
                success = true,
                savedDisplayPath = saved.first,
                savedUri = saved.second,
                artist = finalArtist,
                platform = resolved.platform,
                bytesWritten = bytes.size.toLong(),
            )
        }.getOrElse { err ->
            HdDownloadResult(
                success = false,
                errorMessage = err.message ?: "保存原图失败",
                artist = finalArtist,
                platform = resolved.platform,
            )
        }
    }

    private fun inferExtension(url: String): String {
        val clean = url.substringBefore('?').substringBefore('#')
        val ext = clean.substringAfterLast('.', "").lowercase()
        return when (ext) {
            "png", "jpg", "jpeg", "webp", "gif" -> ext
            else -> "jpg"
        }
    }

    private fun mimeTypeForExtension(ext: String): String = when (ext.lowercase()) {
        "png" -> "image/png"
        "webp" -> "image/webp"
        "gif" -> "image/gif"
        else -> "image/jpeg"
    }

    private fun buildSafeFilename(
        platform: String,
        postId: String,
        artist: String,
        ext: String,
    ): String {
        val cleanArtist = artist
            .replace(Regex("""[\\/:*?"<>|\s]+"""), "_")
            .trim('_')
            .take(40)
        val stem = if (cleanArtist.isNotEmpty()) {
            "${cleanArtist}_${platform}_${postId}"
        } else {
            "${platform}_${postId}"
        }
        return "$stem.$ext"
    }

    private fun writeImageToMediaStore(
        context: Context,
        fileName: String,
        mimeType: String,
        bytes: ByteArray,
    ): Pair<String, Uri?> {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val resolver = context.contentResolver
            val values = ContentValues().apply {
                put(MediaStore.Images.Media.DISPLAY_NAME, fileName)
                put(MediaStore.Images.Media.MIME_TYPE, mimeType)
                put(MediaStore.Images.Media.RELATIVE_PATH, "${Environment.DIRECTORY_PICTURES}/AcgImageTracer")
                put(MediaStore.Images.Media.IS_PENDING, 1)
            }
            val uri = resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values)
                ?: error("无法创建相册图片条目")
            try {
                resolver.openOutputStream(uri)?.use { out ->
                    out.write(bytes)
                } ?: error("无法打开相册输出流")
                values.clear()
                values.put(MediaStore.Images.Media.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
                return "Pictures/AcgImageTracer/$fileName" to uri
            } catch (t: Throwable) {
                runCatching { resolver.delete(uri, null, null) }
                throw t
            }
        } else {
            @Suppress("DEPRECATION")
            val dir = File(
                Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_PICTURES),
                "AcgImageTracer",
            )
            dir.mkdirs()
            val outFile = File(dir, fileName)
            FileOutputStream(outFile).use { it.write(bytes) }
            return outFile.absolutePath to Uri.fromFile(outFile)
        }
    }
}
