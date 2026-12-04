package com.ascrovo.acgtracer.network

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.booleanOrNull
import kotlinx.serialization.json.contentOrNull
import okhttp3.FormBody
import okhttp3.OkHttpClient
import okhttp3.Request
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

data class PixivAccountIdentity(
    val userId: String,
    val userName: String,
)

data class PixivUserFollowInfo(
    val userId: String,
    val userName: String,
    val isFollowed: Boolean,
)

private data class CachedPixivFollow(
    val info: PixivUserFollowInfo,
    val timestampMs: Long,
)

/**
 * Direct Pixiv web AJAX/form client backed by the user's own local PHPSESSID session cookie
 * and dynamically fetched x-csrf-token. Zero credentials leave the device.
 */
class PixivAccountClient {

    private val client: OkHttpClient by lazy {
        OkHttpClient.Builder()
            .connectTimeout(9, TimeUnit.SECONDS)
            .readTimeout(12, TimeUnit.SECONDS)
            .callTimeout(15, TimeUnit.SECONDS)
            .followRedirects(true)
            .build()
    }

    private val followCache = ConcurrentHashMap<String, CachedPixivFollow>()
    private val csrfMutex = Mutex()
    private var cachedSessHash: Int = 0
    private var cachedCsrfToken: String = ""

    fun clearCache() {
        followCache.clear()
        cachedSessHash = 0
        cachedCsrfToken = ""
    }

    fun getCachedFollow(userId: String): PixivUserFollowInfo? {
        val item = followCache[userId] ?: return null
        if (System.currentTimeMillis() - item.timestampMs > CACHE_TTL_MS) {
            followCache.remove(userId)
            return null
        }
        return item.info
    }

    suspend fun verifyLogin(rawCookieOrToken: String): Result<PixivAccountIdentity> = withContext(Dispatchers.IO) {
        val sessId = normalizePhpSessId(rawCookieOrToken)
        if (sessId.isEmpty()) {
            return@withContext Result.failure(IllegalArgumentException("未能识别 PHPSESSID"))
        }
        val uid = extractUserIdFromPhpSessId(sessId)
        val probeUrl = if (uid.isNotEmpty()) "https://www.pixiv.net/users/$uid" else "https://www.pixiv.net/"
        val token = fetchAndCacheCsrfToken(sessId, forceRefresh = true, pageUrl = probeUrl)
            ?: return@withContext Result.failure(IllegalStateException("Pixiv 登录态无效或已过期，请重新登录"))

        if (token.isBlank()) {
            return@withContext Result.failure(IllegalStateException("未获取到有效的 Pixiv CSRF Token"))
        }

        var displayName = ""
        if (uid.isNotEmpty()) {
            val detailResp = httpGet(
                url = "https://www.pixiv.net/ajax/user/$uid?full=0&lang=zh",
                phpSessId = sessId,
                referer = "https://www.pixiv.net/users/$uid",
                acceptJson = true,
            )
            if (detailResp.first in 200..299) {
                val parsed = parsePixivUserDetailJson(detailResp.second)
                if (parsed != null && parsed.userName.isNotBlank()) {
                    displayName = parsed.userName
                }
            }
        }
        Result.success(PixivAccountIdentity(userId = uid, userName = displayName))
    }

    suspend fun resolveAuthorIdByPid(pid: String, phpSessId: String = ""): Pair<String, String>? =
        withContext(Dispatchers.IO) {
            val cleanPid = pid.trim()
            if (cleanPid.isEmpty() || !cleanPid.all(Char::isDigit)) return@withContext null
            val cleanSess = normalizePhpSessId(phpSessId)
            val (code, body) = httpGet(
                url = "https://www.pixiv.net/ajax/illust/$cleanPid",
                phpSessId = cleanSess,
                referer = "https://www.pixiv.net/artworks/$cleanPid",
                acceptJson = true,
            )
            if (code !in 200..299 || body.isBlank()) return@withContext null
            val root = runCatching { Json.parseToJsonElement(body) as? JsonObject }.getOrNull() ?: return@withContext null
            if ((root["error"] as? JsonPrimitive)?.booleanOrNull == true) return@withContext null
            val bodyObj = root["body"] as? JsonObject ?: return@withContext null
            val uid = bodyObj.str("userId")
            val uName = bodyObj.str("userName")
            if (uid.isBlank()) null else (uid to uName)
        }

    suspend fun checkFollowStatus(
        userId: String,
        rawPhpSessId: String,
        forceRefresh: Boolean = false,
    ): Result<PixivUserFollowInfo> = withContext(Dispatchers.IO) {
        val uid = userId.trim()
        val sessId = normalizePhpSessId(rawPhpSessId)
        if (uid.isEmpty() || !uid.all(Char::isDigit)) {
            return@withContext Result.failure(IllegalArgumentException("无效的 Pixiv 作者 ID"))
        }
        if (sessId.isEmpty()) {
            return@withContext Result.failure(IllegalStateException("尚未登录 Pixiv 账号"))
        }
        if (!forceRefresh) {
            getCachedFollow(uid)?.let { return@withContext Result.success(it) }
        }

        val (code, body) = httpGet(
            url = "https://www.pixiv.net/ajax/user/$uid?full=0&lang=zh",
            phpSessId = sessId,
            referer = "https://www.pixiv.net/users/$uid",
            acceptJson = true,
        )
        if (code == 401 || code == 403) {
            return@withContext Result.failure(IllegalStateException("Pixiv 登录已失效，请重新登录"))
        }
        if (code !in 200..299) {
            return@withContext Result.failure(IllegalStateException("Pixiv 查询失败 (HTTP $code)"))
        }
        val info = parsePixivUserDetailJson(body)
            ?: return@withContext Result.failure(IllegalStateException("未登录或无法读取关注状态"))
        followCache[uid] = CachedPixivFollow(info, System.currentTimeMillis())
        Result.success(info)
    }

    suspend fun setFollow(
        userId: String,
        follow: Boolean,
        rawPhpSessId: String,
        restrictPrivate: Boolean = false,
    ): Result<Boolean> = withContext(Dispatchers.IO) {
        val uid = userId.trim()
        val sessId = normalizePhpSessId(rawPhpSessId)
        if (uid.isEmpty() || !uid.all(Char::isDigit)) {
            return@withContext Result.failure(IllegalArgumentException("无效的 Pixiv 作者 ID"))
        }
        if (sessId.isEmpty()) {
            return@withContext Result.failure(IllegalStateException("尚未登录 Pixiv 账号"))
        }

        var lastError: Throwable? = null
        for (attempt in 0..1) {
            val token = fetchAndCacheCsrfToken(
                phpSessId = sessId,
                forceRefresh = attempt > 0,
                pageUrl = "https://www.pixiv.net/users/$uid",
            )
            if (token.isNullOrBlank()) {
                return@withContext Result.failure(IllegalStateException("Pixiv 登录态已失效，请重新登录"))
            }

            val req = if (follow) {
                val form = FormBody.Builder()
                    .add("mode", "add")
                    .add("type", "user")
                    .add("user_id", uid)
                    .add("tag", "")
                    .add("restrict", if (restrictPrivate) "1" else "0")
                    .add("format", "json")
                    .build()
                Request.Builder()
                    .url("https://www.pixiv.net/bookmark_add.php")
                    .post(form)
            } else {
                val form = FormBody.Builder()
                    .add("mode", "del")
                    .add("type", "bookuser")
                    .add("id", uid)
                    .build()
                Request.Builder()
                    .url("https://www.pixiv.net/rpc_group_setting.php")
                    .post(form)
            }
                .header("User-Agent", DESKTOP_UA)
                .header("Cookie", "PHPSESSID=$sessId")
                .header("x-csrf-token", token)
                .header("Origin", "https://www.pixiv.net")
                .header("Referer", "https://www.pixiv.net/users/$uid")
                .header("Accept", "application/json")
                .build()

            val (code, respBody) = runCatching {
                client.newCall(req).execute().use { resp ->
                    resp.code to resp.body.string()
                }
            }.getOrElse { exc ->
                lastError = exc
                continue
            }

            if ((code == 400 || code == 403) && attempt == 0) {
                continue
            }
            val actionRes = parsePixivFollowActionJson(respBody, code)
            if (actionRes.isSuccess) {
                val prev = followCache[uid]?.info
                followCache[uid] = CachedPixivFollow(
                    info = PixivUserFollowInfo(
                        userId = uid,
                        userName = prev?.userName.orEmpty(),
                        isFollowed = follow,
                    ),
                    timestampMs = System.currentTimeMillis(),
                )
                return@withContext Result.success(follow)
            }
            lastError = actionRes.exceptionOrNull()
        }

        Result.failure(lastError ?: IllegalStateException("Pixiv 关注操作失败"))
    }

    private suspend fun fetchAndCacheCsrfToken(
        phpSessId: String,
        forceRefresh: Boolean,
        pageUrl: String,
    ): String? = csrfMutex.withLock {
        val hash = phpSessId.hashCode()
        if (!forceRefresh && cachedSessHash == hash && cachedCsrfToken.isNotBlank()) {
            return@withLock cachedCsrfToken
        }
        val (code, html) = httpGet(
            url = pageUrl,
            phpSessId = phpSessId,
            referer = "https://www.pixiv.net/",
            acceptJson = false,
        )
        if (code !in 200..299 || html.isBlank()) return@withLock null
        val tok = extractCsrfTokenFromHtml(html)
        if (tok.isNotBlank()) {
            cachedSessHash = hash
            cachedCsrfToken = tok
            tok
        } else {
            null
        }
    }

    private fun httpGet(
        url: String,
        phpSessId: String,
        referer: String,
        acceptJson: Boolean,
    ): Pair<Int, String> {
        val builder = Request.Builder()
            .url(url)
            .header("User-Agent", DESKTOP_UA)
            .header("Referer", referer)
            .header("Accept", if (acceptJson) "application/json" else "text/html,application/xhtml+xml")
        if (phpSessId.isNotBlank()) {
            builder.header("Cookie", "PHPSESSID=$phpSessId")
        }
        return runCatching {
            client.newCall(builder.build()).execute().use { resp ->
                resp.code to resp.body.string()
            }
        }.getOrDefault(0 to "")
    }

    companion object {
        private const val CACHE_TTL_MS = 5 * 60 * 1000L
        private const val DESKTOP_UA =
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"

        private val PHPSESSID_PAIR_RE = Regex("""(?:^|[;\s])PHPSESSID=([^;\s]+)""", RegexOption.IGNORE_CASE)
        private val UID_PREFIX_RE = Regex("""^(\d+)_""")
        private val CSRF_PATTERNS = listOf(
            Regex(""""token"\s*:\s*"([a-fA-F0-9]{32})""""),
            Regex("""&quot;token&quot;\s*:\s*&quot;([a-fA-F0-9]{32})&quot;"""),
            Regex("""token\s*=\s*['"]([a-fA-F0-9]{32})['"]"""),
        )

        fun normalizePhpSessId(raw: String): String {
            val trimmed = raw.trim()
            if (trimmed.isEmpty()) return ""
            PHPSESSID_PAIR_RE.find(trimmed)?.let { return it.groupValues[1].trim() }
            if (trimmed.contains(';')) {
                for (part in trimmed.split(';')) {
                    val clean = part.trim()
                    if (clean.startsWith("PHPSESSID=", ignoreCase = true)) {
                        return clean.substringAfter('=').trim()
                    }
                }
            }
            return trimmed.removePrefix("PHPSESSID=").removePrefix("phpsessid=").trim()
        }

        fun extractUserIdFromPhpSessId(sessId: String): String {
            val norm = normalizePhpSessId(sessId)
            return UID_PREFIX_RE.find(norm)?.groupValues?.getOrNull(1).orEmpty()
        }

        fun extractCsrfTokenFromHtml(html: String): String {
            if (html.isBlank()) return ""
            for (re in CSRF_PATTERNS) {
                val m = re.find(html)
                if (m != null) return m.groupValues[1]
            }
            return ""
        }

        fun parsePixivUserDetailJson(jsonBody: String): PixivUserFollowInfo? {
            if (jsonBody.isBlank()) return null
            val root = runCatching { Json.parseToJsonElement(jsonBody) as? JsonObject }.getOrNull() ?: return null
            if ((root["error"] as? JsonPrimitive)?.booleanOrNull == true) return null
            val body = root["body"] as? JsonObject ?: return null
            val followed = (body["isFollowed"] as? JsonPrimitive)?.booleanOrNull ?: return null
            val userId = body.str("userId")
            val userName = body.str("name")
            return PixivUserFollowInfo(
                userId = userId,
                userName = userName,
                isFollowed = followed,
            )
        }

        fun parsePixivFollowActionJson(jsonBody: String, httpCode: Int): Result<Unit> {
            if (httpCode !in 200..299) {
                return Result.failure(IllegalStateException("Pixiv 请求返回 HTTP $httpCode"))
            }
            val trimmed = jsonBody.trim()
            if (trimmed.startsWith("{")) {
                val root = runCatching { Json.parseToJsonElement(trimmed) as? JsonObject }.getOrNull()
                if (root != null) {
                    val isErr = (root["error"] as? JsonPrimitive)?.booleanOrNull == true
                    if (isErr) {
                        val msg = root.str("message").ifBlank { "Pixiv 拒绝了操作，请检查登录状态" }
                        return Result.failure(IllegalStateException(msg))
                    }
                }
            }
            return Result.success(Unit)
        }

        private fun JsonObject.str(key: String): String =
            (this[key] as? JsonPrimitive)?.takeIf { it !is JsonNull }?.contentOrNull?.trim().orEmpty()
    }
}
