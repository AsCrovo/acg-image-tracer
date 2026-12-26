package com.ascrovo.acgtracer.network

import android.content.ContentValues
import android.content.Context
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.ShareImageIngestor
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
import java.io.InputStream
import java.net.InetAddress
import java.net.URI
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
    const val MAX_URL_IMAGE_BYTES = 30L * 1024L * 1024L
    private const val MAX_HD_IMAGE_BYTES = 80L * 1024L * 1024L
    private const val MAX_REDIRECTS = 5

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

    suspend fun resolveHdImage(
        sourceUrl: String,
        pageIndex: Int = 0,
        pixivPhpSessId: String = "",
    ): Result<ResolvedHdImage> =
        withContext(Dispatchers.IO) {
            val target = parseHdTargetUrl(sourceUrl, pageIndex)
                ?: return@withContext Result.failure(
                    IllegalArgumentException("暂不支持直接解析该站点原图，请在浏览器中打开页面保存"),
                )

            runCatching {
                val cleanSess = PixivAccountClient.normalizePhpSessId(pixivPhpSessId)
                val request = Request.Builder()
                    .url(target.apiUrl)
                    .header("User-Agent", USER_AGENT)
                    .header("Accept", "application/json, text/plain, */*")
                    .apply {
                        if (target.referer.isNotBlank()) {
                            header("Referer", target.referer)
                        }
                        if (target.platform == "pixiv" && cleanSess.isNotBlank()) {
                            header("Cookie", "PHPSESSID=$cleanSess")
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
        pixivPhpSessId: String = "",
    ): HdDownloadResult = withContext(Dispatchers.IO) {
        val resolved = resolveHdImage(sourceUrl, pageIndex, pixivPhpSessId).getOrElse { err ->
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
                    val referer = resolved.referer.ifBlank { inferRefererForUrl(resolved.downloadUrl) }
                    if (referer.isNotBlank()) {
                        header("Referer", referer)
                    }
                }
                .build()

            val mimeType = mimeTypeForExtension(resolved.suggestedExtension)
            val saved = httpClient.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    error("下载原图失败 (HTTP ${resp.code})")
                }
                val contentType = resp.header("Content-Type").orEmpty().substringBefore(';').trim().lowercase()
                if (contentType.isNotEmpty() && !contentType.startsWith("image/") && contentType != "application/octet-stream") {
                    error("站点返回非图片内容 ($contentType)，可能需在浏览器登录下载")
                }
                val contentLen = resp.header("Content-Length")?.toLongOrNull() ?: 0L
                if (contentLen > MAX_HD_IMAGE_BYTES) {
                    error("原图体积超过限制（最大 ${MAX_HD_IMAGE_BYTES / (1024 * 1024)} MB）")
                }
                val body = resp.body ?: error("下载到的原图数据为空")
                streamImageToMediaStore(
                    context = context,
                    fileName = filename,
                    mimeType = mimeType,
                    input = body.byteStream(),
                    maxBytes = MAX_HD_IMAGE_BYTES,
                )
            }

            HdDownloadResult(
                success = true,
                savedDisplayPath = saved.first,
                savedUri = saved.second,
                artist = finalArtist,
                platform = resolved.platform,
                bytesWritten = saved.third,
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

    fun isHttpImageUrl(raw: String): Boolean {
        val text = raw.trim()
        if (text.isEmpty() || text.any(Char::isWhitespace)) return false
        return runCatching {
            val uri = URI(text)
            val scheme = uri.scheme?.lowercase().orEmpty()
            (scheme == "http" || scheme == "https") && !uri.host.isNullOrBlank()
        }.getOrDefault(false)
    }

    fun inferRefererForUrl(url: String): String {
        val host = runCatching { URI(url).host?.lowercase().orEmpty() }.getOrDefault("")
        return when {
            host.endsWith("pximg.net") || host.endsWith("pixiv.net") -> "https://www.pixiv.net/"
            host.endsWith("twimg.com") || host.endsWith("x.com") || host.endsWith("twitter.com") -> "https://x.com/"
            host.endsWith("hdslb.com") || host.endsWith("bilibili.com") -> "https://www.bilibili.com/"
            host.endsWith("yande.re") -> "https://yande.re/"
            host.endsWith("konachan.com") || host.endsWith("konachan.net") -> "https://$host/"
            host.endsWith("gelbooru.com") -> "https://gelbooru.com/"
            host.endsWith("donmai.us") -> "https://$host/"
            else -> ""
        }
    }

    private fun validatePublicHttpUrl(url: String): String {
        if (!isHttpImageUrl(url)) error("请输入有效的 http:// 或 https:// 图片链接")
        val uri = URI(url.trim())
        val host = uri.host?.trim()?.lowercase().orEmpty()
        if (host == "localhost" || host == "localhost.localdomain" || host.endsWith(".local")) {
            error("出于安全考虑，禁止访问本地/内网地址")
        }
        val addrs = runCatching { InetAddress.getAllByName(host) }.getOrNull()
        addrs?.forEach { addr ->
            if (addr.isLoopbackAddress || addr.isSiteLocalAddress || addr.isLinkLocalAddress ||
                addr.isAnyLocalAddress || addr.isMulticastAddress
            ) {
                error("出于安全考虑，禁止访问私有或回环 IP")
            }
        }
        return url.trim()
    }

    /**
     * Streams a pasted HTTP/HTTPS image URL into private cache with SSRF protection,
     * Content-Type check, and size limit, then prepares it for immediate parallel search.
     */
    suspend fun downloadImageUrlToPrepared(
        context: Context,
        rawUrl: String,
        maxBytes: Long = MAX_URL_IMAGE_BYTES,
    ): Result<PreparedSearchImage> = withContext(Dispatchers.IO) {
        runCatching {
            val noRedirectClient = httpClient.newBuilder()
                .followRedirects(false)
                .followSslRedirects(false)
                .build()
            var currentUrl = validatePublicHttpUrl(rawUrl)
            val cacheDir = File(context.cacheDir, "url_imports").apply { mkdirs() }
            cacheDir.listFiles()
                ?.sortedByDescending { it.lastModified() }
                ?.drop(16)
                ?.forEach { runCatching { it.delete() } }

            var savedFile: File? = null
            var displayName = "url_image.jpg"

            for (hop in 0..MAX_REDIRECTS) {
                currentUrl = validatePublicHttpUrl(currentUrl)
                val req = Request.Builder()
                    .url(currentUrl)
                    .header("User-Agent", USER_AGENT)
                    .apply {
                        val ref = inferRefererForUrl(currentUrl)
                        if (ref.isNotBlank()) header("Referer", ref)
                    }
                    .build()

                val nextRedirect = noRedirectClient.newCall(req).execute().use { resp ->
                    if (resp.code in listOf(301, 302, 303, 307, 308)) {
                        val loc = resp.header("Location")?.trim().orEmpty()
                        if (loc.isEmpty()) error("图片链接重定向缺少目标地址")
                        return@use URI(currentUrl).resolve(loc).toString()
                    }
                    if (!resp.isSuccessful) {
                        error("下载图片失败 (HTTP ${resp.code})")
                    }
                    val contentType = resp.header("Content-Type").orEmpty().substringBefore(';').trim().lowercase()
                    if (contentType.isNotEmpty() && !contentType.startsWith("image/") && contentType != "application/octet-stream") {
                        error("链接返回非图片内容 ($contentType)，请粘贴图片直链")
                    }
                    val contentLen = resp.header("Content-Length")?.toLongOrNull() ?: 0L
                    if (contentLen > maxBytes) {
                        error("图片体积超过限制（最大 ${maxBytes / (1024 * 1024)} MB）")
                    }
                    val body = resp.body ?: error("下载到的图片数据为空")
                    val ext = when (contentType) {
                        "image/png" -> "png"
                        "image/webp" -> "webp"
                        "image/gif" -> "gif"
                        "image/bmp" -> "bmp"
                        else -> inferExtension(currentUrl)
                    }
                    val rawPathName = runCatching {
                        URI(currentUrl).path.substringAfterLast('/').replace(Regex("""[^A-Za-z0-9._\-]+"""), "_")
                    }.getOrDefault("")
                    val cleanStem = rawPathName.substringBeforeLast('.').take(72).ifBlank { "url_${System.currentTimeMillis()}" }
                    displayName = "$cleanStem.$ext"
                    val outFile = File(cacheDir, "${System.currentTimeMillis()}_$displayName")
                    try {
                        copyStreamWithLimit(body.byteStream(), FileOutputStream(outFile), maxBytes)
                    } catch (t: Throwable) {
                        outFile.delete()
                        throw t
                    }
                    savedFile = outFile
                    null
                }
                if (nextRedirect == null) break
                currentUrl = nextRedirect
                if (hop == MAX_REDIRECTS) error("图片链接重定向次数过多")
            }

            val finalFile = savedFile ?: error("未能下载图片")
            try {
                val prepared = ShareImageIngestor.ingestUris(
                    context = context,
                    uris = listOf(Uri.fromFile(finalFile)),
                    originalFilenameHint = displayName,
                )
                prepared.firstOrNull() ?: error("下载的内容不是有效的图片文件")
            } finally {
                runCatching { finalFile.delete() }
            }
        }
    }

    private fun copyStreamWithLimit(input: InputStream, output: java.io.OutputStream, maxBytes: Long): Long {
        var total = 0L
        val buf = ByteArray(64 * 1024)
        input.use { inp ->
            output.use { out ->
                while (true) {
                    val read = inp.read(buf)
                    if (read <= 0) break
                    total += read
                    if (total > maxBytes) {
                        error("图片体积超过限制（最大 ${maxBytes / (1024 * 1024)} MB）")
                    }
                    out.write(buf, 0, read)
                }
            }
        }
        if (total == 0L) error("下载到的图片数据为空")
        return total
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

    private fun streamImageToMediaStore(
        context: Context,
        fileName: String,
        mimeType: String,
        input: InputStream,
        maxBytes: Long,
    ): Triple<String, Uri?, Long> {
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
                val out = resolver.openOutputStream(uri) ?: error("无法打开相册输出流")
                val written = copyStreamWithLimit(input, out, maxBytes)
                values.clear()
                values.put(MediaStore.Images.Media.IS_PENDING, 0)
                resolver.update(uri, values, null, null)
                return Triple("Pictures/AcgImageTracer/$fileName", uri, written)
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
            var outFile = File(dir, fileName)
            if (outFile.exists()) {
                val stem = fileName.substringBeforeLast('.')
                val ext = fileName.substringAfterLast('.', "jpg")
                var idx = 1
                while (outFile.exists()) {
                    outFile = File(dir, "${stem}_$idx.$ext")
                    idx++
                }
            }
            val written = copyStreamWithLimit(input, FileOutputStream(outFile), maxBytes)
            return Triple(outFile.absolutePath, Uri.fromFile(outFile), written)
        }
    }
}
