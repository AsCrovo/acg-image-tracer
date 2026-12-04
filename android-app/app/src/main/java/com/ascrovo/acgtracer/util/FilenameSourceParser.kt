package com.ascrovo.acgtracer.util

import java.net.URLEncoder

data class FilenameClue(
    val matched: Boolean = false,
    val platform: String = "",
    val pid: String = "",
    val pageIndex: Int? = null,
    val artist: String = "",
    val authorId: String = "",
    val title: String = "",
    val work: String = "",
    val character: String = "",
    val tags: List<String> = emptyList(),
    val md5: String = "",
    val sourceUrl: String = "",
    val postUrl: String = "",
    val originalSourceUrl: String = "",
    val originalPlatform: String = "",
    val note: String = "",
    val highConfidence: Boolean = false,
    val enriched: Boolean = false,
) {
    val primaryUrl: String
        get() = originalSourceUrl.ifBlank { sourceUrl.ifBlank { postUrl } }

    val booruPostUrl: String
        get() = postUrl.takeIf { it.isNotBlank() && it != primaryUrl }.orEmpty()
}

/**
 * Fast filename source recognition for ACG conventions:
 * Pixiv PID / p0, drawn_by_<artist>, Yande.re, Konachan, Danbooru, Gelbooru, Safebooru, Twitter/X, and MD5.
 */
object FilenameSourceParser {

    private val IMAGE_EXT_RE = Regex(
        """\.(?:png|jpe?g|webp|gif|bmp|avif|heic|heif|jfif|tiff?)$""",
        RegexOption.IGNORE_CASE,
    )

    // 1. Strict Pixiv: 151703767_p0.png or 151703767_p0_master1200.jpg
    private val PIXIV_STRICT_RE = Regex(
        """^(\d{6,11})_p(\d+)(?:_master\d+|_square\d+)?$""",
        RegexOption.IGNORE_CASE,
    )

    // 2. Explicit pid/pixiv/illust keyword: pid_151703767.jpg, [pixiv]151703767_p1.png
    private val PIXIV_KEYWORD_RE = Regex(
        """(?:^|[_\-\s\[\(])(?:pid|pixiv|illust)[_\-=\s:#]*(\d{6,11})(?:[_\-]p(\d+))?""",
        RegexOption.IGNORE_CASE,
    )

    // 3. Embedded <pid>_p<page> anywhere in filename: artist_151703767_p0.png
    private val PIXIV_EMBEDDED_PAGE_RE = Regex(
        """(?:^|[\s_\-\[\(])(\d{6,11})_p(\d+)(?:$|[\s_\-\]\)\.])""",
        RegexOption.IGNORE_CASE,
    )

    // 4. Danbooru / Gelbooru drawn_by pattern
    private val DRAWN_BY_RE = Regex(
        """^(.*?)drawn_by_([a-zA-Z0-9_\-\.\(\)]+?)(?:__([0-9a-fA-F]{32}))?$""",
        RegexOption.IGNORE_CASE,
    )

    // 5-7. Booru post ID patterns
    private val YANDERE_RE = Regex(
        """^yande\.re[\s_]+(\d+)(?:[\s_]+(.+))?$""",
        RegexOption.IGNORE_CASE,
    )
    private val KONACHAN_RE = Regex(
        """^Konachan\.(?:com|net)[\s\-_]+(\d+)(?:[\s\-_]+(.+))?$""",
        RegexOption.IGNORE_CASE,
    )
    private val BOORU_ID_RE = Regex(
        """^(danbooru|gelbooru|safebooru)[_\-\s]+(\d+)(?:[_\-\s]+(.+))?$""",
        RegexOption.IGNORE_CASE,
    )

    // 8. X / Twitter pattern (e.g. twitter_handle_1890123456789012345_1.jpg)
    private val TWITTER_RE = Regex(
        """(?:^|[_\-\s])(?:twitter|x)[_\-]+([A-Za-z0-9_]{1,15})[_\-]+(\d{15,20})(?:[_\-]\d+)?""",
        RegexOption.IGNORE_CASE,
    )

    // 9. Pure 32-char MD5 stem
    private val MD5_STEM_RE = Regex("""^[0-9a-fA-F]{32}$""")

    private val MULTI_UNDERSCORE_RE = Regex("""__+""")
    private val WHITESPACE_RE = Regex("""\s+""")

    fun parse(pathOrName: String): FilenameClue {
        val baseName = pathOrName
            .trim()
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .trim()
        if (baseName.isEmpty()) return FilenameClue()

        // Strip only a known trailing image extension so dots inside "yande.re" or "Konachan.com" remain intact.
        val stem = IMAGE_EXT_RE.replace(baseName, "").trim()
        if (stem.isEmpty()) return FilenameClue()

        // 1. Strict Pixiv: 151703767_p0.png or 151703767_p0_master1200.jpg
        PIXIV_STRICT_RE.matchEntire(stem)?.let { m ->
            val pid = m.groupValues[1]
            val page = m.groupValues[2].toIntOrNull()
            val url = "https://www.pixiv.net/artworks/$pid"
            val pageText = page?.let { "p$it" }.orEmpty()
            return FilenameClue(
                matched = true,
                platform = "Pixiv",
                pid = pid,
                pageIndex = page,
                title = if (pageText.isNotEmpty()) "Pixiv #$pid ($pageText)" else "Pixiv #$pid",
                sourceUrl = url,
                postUrl = url,
                note = "文件名直出 Pixiv PID=$pid" + if (pageText.isNotEmpty()) ", $pageText" else "",
                highConfidence = true,
            )
        }

        // 2. Explicit pid/pixiv/illust keyword: pid_151703767.jpg, [pixiv]151703767_p1.png
        PIXIV_KEYWORD_RE.find(stem)?.let { m ->
            val pid = m.groupValues[1]
            val page = m.groupValues[2].takeIf { it.isNotEmpty() }?.toIntOrNull()
            val url = "https://www.pixiv.net/artworks/$pid"
            val pageSuffix = page?.let { " (p$it)" }.orEmpty()
            return FilenameClue(
                matched = true,
                platform = "Pixiv",
                pid = pid,
                pageIndex = page,
                title = "Pixiv #$pid$pageSuffix",
                sourceUrl = url,
                postUrl = url,
                note = "文件名关键字识别 Pixiv PID=$pid$pageSuffix",
                highConfidence = true,
            )
        }

        // 3. Embedded <pid>_p<page> anywhere in filename: artist_151703767_p0.png
        PIXIV_EMBEDDED_PAGE_RE.find(stem)?.let { m ->
            val pid = m.groupValues[1]
            val page = m.groupValues[2].toIntOrNull()
            val url = "https://www.pixiv.net/artworks/$pid"
            val pageText = page?.let { "p$it" }.orEmpty()
            return FilenameClue(
                matched = true,
                platform = "Pixiv",
                pid = pid,
                pageIndex = page,
                title = if (pageText.isNotEmpty()) "Pixiv #$pid ($pageText)" else "Pixiv #$pid",
                sourceUrl = url,
                postUrl = url,
                note = "文件名嵌入 Pixiv PID=$pid" + if (pageText.isNotEmpty()) ", $pageText" else "",
                highConfidence = true,
            )
        }

        // 4. Danbooru drawn_by_<artist>(__<md5>)
        DRAWN_BY_RE.matchEntire(stem)?.let { m ->
            val prefix = m.groupValues[1].trim('_', ' ')
            val artistTag = m.groupValues[2].trim('_', ' ')
            val md5Hex = m.groupValues[3].lowercase()
            val prefixTags = MULTI_UNDERSCORE_RE
                .split(prefix)
                .map { it.trim('_', ' ') }
                .filter { it.isNotEmpty() }
            val postUrl = if (md5Hex.isNotEmpty()) {
                "https://danbooru.donmai.us/posts?md5=$md5Hex"
            } else {
                "https://danbooru.donmai.us/posts?tags=${URLEncoder.encode(artistTag, "UTF-8")}"
            }
            return FilenameClue(
                matched = true,
                platform = "Danbooru",
                artist = artistTag,
                title = "drawn_by $artistTag",
                tags = prefixTags,
                md5 = md5Hex,
                sourceUrl = postUrl,
                postUrl = postUrl,
                note = "文件名 drawn_by 识别画师=$artistTag" +
                    if (md5Hex.isNotEmpty()) ", MD5=${md5Hex.take(8)}..." else "",
                highConfidence = true,
            )
        }

        // 5. Yande.re
        YANDERE_RE.matchEntire(stem)?.let { m ->
            val pid = m.groupValues[1]
            val rawTags = m.groupValues[2].trim()
            val tags = if (rawTags.isEmpty()) emptyList() else WHITESPACE_RE.split(rawTags).filter { it.isNotBlank() }
            val url = "https://yande.re/post/show/$pid"
            return FilenameClue(
                matched = true,
                platform = "Yande.re",
                pid = pid,
                title = "yande.re #$pid",
                tags = tags,
                sourceUrl = url,
                postUrl = url,
                note = "文件名识别 Yande.re #$pid",
                highConfidence = true,
            )
        }

        // 6. Konachan
        KONACHAN_RE.matchEntire(stem)?.let { m ->
            val pid = m.groupValues[1]
            val rawTags = m.groupValues[2].trim()
            val tags = if (rawTags.isEmpty()) emptyList() else WHITESPACE_RE.split(rawTags).filter { it.isNotBlank() }
            val url = "https://konachan.com/post/show/$pid"
            return FilenameClue(
                matched = true,
                platform = "Konachan",
                pid = pid,
                title = "Konachan #$pid",
                tags = tags,
                sourceUrl = url,
                postUrl = url,
                note = "文件名识别 Konachan #$pid",
                highConfidence = true,
            )
        }

        // 7. Danbooru / Gelbooru / Safebooru explicit prefix ID
        BOORU_ID_RE.matchEntire(stem)?.let { m ->
            val site = m.groupValues[1].lowercase()
            val pid = m.groupValues[2]
            val url = when (site) {
                "danbooru" -> "https://danbooru.donmai.us/posts/$pid"
                "safebooru" -> "https://safebooru.donmai.us/posts/$pid"
                else -> "https://gelbooru.com/index.php?page=post&s=view&id=$pid"
            }
            val platformName = site.replaceFirstChar { it.uppercaseChar() }
            return FilenameClue(
                matched = true,
                platform = platformName,
                pid = pid,
                title = "$site #$pid",
                sourceUrl = url,
                postUrl = url,
                note = "文件名识别 $site #$pid",
                highConfidence = true,
            )
        }

        // 8. Twitter / X filename
        TWITTER_RE.find(stem)?.let { m ->
            val handle = m.groupValues[1]
            val tweetId = m.groupValues[2]
            val url = "https://x.com/$handle/status/$tweetId"
            return FilenameClue(
                matched = true,
                platform = "X/Twitter",
                pid = tweetId,
                artist = "@$handle",
                authorId = handle,
                title = "X/@$handle ($tweetId)",
                sourceUrl = url,
                postUrl = url,
                note = "文件名识别 Twitter @$handle / $tweetId",
                highConfidence = true,
            )
        }

        // 9. Pure 32-hex MD5 filename (needs Danbooru/Safebooru MD5 lookup to confirm)
        if (MD5_STEM_RE.matches(stem)) {
            val md5Hex = stem.lowercase()
            return FilenameClue(
                matched = true,
                platform = "MD5",
                md5 = md5Hex,
                postUrl = "https://danbooru.donmai.us/posts?md5=$md5Hex",
                note = "疑似 32位 MD5 文件名 (${md5Hex.take(8)}...)，正自动联网核验图站",
                highConfidence = false,
            )
        }

        return FilenameClue()
    }
}
