package com.ascrovo.acgtracer.util

import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json

enum class SocialPlatform {
    PIXIV,
    X,
}

data class FollowTarget(
    val platform: SocialPlatform,
    val accountId: String,
    val displayName: String = "",
    val fallbackPid: String = "",
) {
    val cacheKey: String
        get() = when (platform) {
            SocialPlatform.PIXIV -> "pixiv:${accountId.ifBlank { "pid_$fallbackPid" }}"
            SocialPlatform.X -> "x:${accountId.removePrefix("@").lowercase()}"
        }

    val profileUrl: String
        get() = when (platform) {
            SocialPlatform.PIXIV -> if (accountId.isNotBlank()) {
                "https://www.pixiv.net/users/$accountId"
            } else {
                "https://www.pixiv.net/artworks/$fallbackPid"
            }
            SocialPlatform.X -> "https://x.com/${accountId.removePrefix("@")}"
        }
}

enum class FollowCheckState {
    NOT_LINKED,
    IDLE,
    CHECKING,
    FOLLOWING,
    NOT_FOLLOWING,
    UPDATING,
    NEED_INTERACTION,
    ERROR,
}

data class FollowUiState(
    val state: FollowCheckState = FollowCheckState.IDLE,
    val detail: String = "",
    val resolvedUserId: String = "",
    val resolvedName: String = "",
)

@Serializable
data class XDomProbeResult(
    val status: String = "loading",
    val displayName: String = "",
    val handle: String = "",
)

object SocialFollowLogic {

    private val json = Json {
        ignoreUnknownKeys = true
        isLenient = true
        coerceInputValues = true
    }

    private val PIXIV_USER_URL_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?(?:users/|member\.php\?[^#]*\bid=)(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val PIXIV_ILLUST_URL_RE = Regex(
        """https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?(?:artworks/|member_illust\.php\?[^#]*\billust_id=)(\d+)""",
        RegexOption.IGNORE_CASE,
    )
    private val X_URL_HANDLE_RE = Regex(
        """https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})(?:/status/\d+|/?$|[?#])""",
        RegexOption.IGNORE_CASE,
    )
    private val BARE_HANDLE_RE = Regex("""^[A-Za-z0-9_]{1,30}$""")
    private val PREFIXED_X_ARTIST_RE = Regex(
        """^(?:twitter|x)\s+@([A-Za-z0-9_]{1,30})$""",
        RegexOption.IGNORE_CASE,
    )
    private val PREFIXED_X_PREFIX_RE = Regex(
        """^(?:twitter|x)\s+@""",
        RegexOption.IGNORE_CASE,
    )
    private val RESERVED_X_HANDLES = setOf(
        "i",
        "home",
        "search",
        "explore",
        "intent",
        "hashtag",
        "settings",
        "login",
        "account",
        "notifications",
        "messages",
    )

    fun resolveFollowTarget(
        platform: String,
        originalPlatform: String,
        authorId: String,
        artist: String,
        pid: String,
        primaryUrl: String,
        secondaryUrl: String = "",
    ): FollowTarget? {
        val effPlatform = originalPlatform.trim().ifBlank { platform.trim() }
        val lowerEff = effPlatform.lowercase()
        val urls = listOf(primaryUrl.trim(), secondaryUrl.trim()).filter { it.isNotEmpty() }

        val prefixedXHandle = artist.trim()
            .let { PREFIXED_X_ARTIST_RE.find(it)?.groupValues?.getOrNull(1).orEmpty() }
            .takeIf { it.isNotEmpty() && it.lowercase() !in RESERVED_X_HANDLES }
            .orEmpty()

        val isX = lowerEff.contains("twitter") ||
            lowerEff == "x" ||
            lowerEff.contains("x/") ||
            urls.any { it.contains("x.com/", true) || it.contains("twitter.com/", true) }

        // Gelbooru/Moebooru posts without a Source URL only expose the artist as a
        // "Twitter @handle" / "X @handle" tag — still treat that as an X target.
        val artistLooksPrefixed = PREFIXED_X_PREFIX_RE.containsMatchIn(artist.trim())
        val authorIdHandle = authorId.trim().removePrefix("@")
            .takeIf { BARE_HANDLE_RE.matches(it) && it.lowercase() !in RESERVED_X_HANDLES }
            .orEmpty()
        val fallbackIsX = !isX && (prefixedXHandle.isNotEmpty() ||
            (artistLooksPrefixed && authorIdHandle.isNotEmpty()))

        val isPixiv = lowerEff.contains("pixiv") ||
            urls.any { it.contains("pixiv.net/", true) || it.contains("pximg.net/", true) }

        if (isX || fallbackIsX) {
            var handle = authorId.trim().removePrefix("@")
            if (handle.isBlank() || handle.lowercase() in RESERVED_X_HANDLES) {
                handle = ""
                for (u in urls) {
                    val m = X_URL_HANDLE_RE.find(u)
                    val cand = m?.groupValues?.getOrNull(1)?.trim().orEmpty()
                    if (cand.isNotEmpty() && cand.lowercase() !in RESERVED_X_HANDLES) {
                        handle = cand
                        break
                    }
                }
            }
            if (handle.isBlank() && prefixedXHandle.isNotEmpty()) {
                handle = prefixedXHandle
            }
            if (handle.isBlank()) {
                val trimmedArtist = artist.trim()
                if (trimmedArtist.startsWith("@")) {
                    val cand = trimmedArtist.removePrefix("@").trim()
                    if (BARE_HANDLE_RE.matches(cand) && cand.lowercase() !in RESERVED_X_HANDLES) {
                        handle = cand
                    }
                }
            }
            if (handle.isNotBlank() && BARE_HANDLE_RE.matches(handle)) {
                return FollowTarget(
                    platform = SocialPlatform.X,
                    accountId = handle,
                    displayName = artist.trim().ifBlank { "@$handle" },
                    fallbackPid = pid.trim(),
                )
            }
            return null
        }

        if (isPixiv) {
            var uid = authorId.trim().takeIf { it.isNotEmpty() && it.all(Char::isDigit) }.orEmpty()
            if (uid.isBlank()) {
                for (u in urls) {
                    val cand = PIXIV_USER_URL_RE.find(u)?.groupValues?.getOrNull(1).orEmpty()
                    if (cand.isNotEmpty()) {
                        uid = cand
                        break
                    }
                }
            }
            var fallbackPid = pid.trim().takeIf { it.isNotEmpty() && it.all(Char::isDigit) }.orEmpty()
            if (fallbackPid.isBlank()) {
                for (u in urls) {
                    val cand = PIXIV_ILLUST_URL_RE.find(u)?.groupValues?.getOrNull(1).orEmpty()
                    if (cand.isNotEmpty()) {
                        fallbackPid = cand
                        break
                    }
                }
            }
            if (uid.isNotBlank() || fallbackPid.isNotBlank()) {
                return FollowTarget(
                    platform = SocialPlatform.PIXIV,
                    accountId = uid,
                    displayName = artist.trim().ifBlank {
                        if (uid.isNotBlank()) "UID:$uid" else "PID:$fallbackPid"
                    },
                    fallbackPid = fallbackPid,
                )
            }
        }

        return null
    }

    fun hasXAuthCookies(rawCookieHeader: String?): Boolean {
        if (rawCookieHeader.isNullOrBlank()) return false
        var hasAuthToken = false
        var hasCt0 = false
        for (part in rawCookieHeader.split(';')) {
            val eqIdx = part.indexOf('=')
            if (eqIdx <= 0) continue
            val name = part.substring(0, eqIdx).trim()
            val value = part.substring(eqIdx + 1).trim()
            if (name == "auth_token" && value.isNotEmpty()) hasAuthToken = true
            if (name == "ct0" && value.isNotEmpty()) hasCt0 = true
        }
        return hasAuthToken && hasCt0
    }

    fun parseXDomProbeResult(rawJsResult: String): XDomProbeResult {
        val trimmed = rawJsResult.trim()
        if (trimmed.isEmpty() || trimmed == "null" || trimmed == "\"\"") {
            return XDomProbeResult(status = "loading")
        }
        val unwrapped = if (trimmed.startsWith("\"") && trimmed.endsWith("\"")) {
            runCatching { Json.decodeFromString<String>(trimmed) }.getOrDefault("")
        } else {
            trimmed
        }
        if (unwrapped.isBlank()) return XDomProbeResult(status = "loading")
        return runCatching {
            json.decodeFromString(XDomProbeResult.serializer(), unwrapped)
        }.getOrDefault(XDomProbeResult(status = "error"))
    }
}
