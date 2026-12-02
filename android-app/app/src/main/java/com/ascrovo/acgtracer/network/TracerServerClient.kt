package com.ascrovo.acgtracer.network

import com.ascrovo.acgtracer.data.ConnectionMode
import com.ascrovo.acgtracer.data.ServerConnectionSettings
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.asRequestBody
import java.io.File
import java.io.IOException
import java.util.concurrent.TimeUnit

@Serializable
data class HealthUpstreamInfo(
    @SerialName("aistudio_reachable") val aistudioReachable: Boolean = false,
    @SerialName("models_count") val modelsCount: Int = 0,
    @SerialName("models_sample") val modelsSample: List<String> = emptyList(),
    val error: String = "",
)

@Serializable
data class HealthResponse(
    val status: String = "",
    val listen: String = "",
    @SerialName("flash_model") val flashModel: String = "",
    @SerialName("pro_model") val proModel: String = "",
    val upstream: HealthUpstreamInfo = HealthUpstreamInfo(),
)

@Serializable
data class AiCharacterCandidate(
    @SerialName("name_zh") val nameZh: String = "",
    @SerialName("name_ja") val nameJa: String = "",
    @SerialName("danbooru_tag") val danbooruTag: String = "",
    @SerialName("work_title") val workTitle: String = "",
    val confidence: Double = 0.0,
    @SerialName("visual_evidence") val visualEvidence: String = "",
)

@Serializable
data class AiOcrClues(
    @SerialName("artist_signatures") val artistSignatures: List<String> = emptyList(),
    val watermarks: List<String> = emptyList(),
    @SerialName("dialogue_text") val dialogueText: String = "",
    @SerialName("urls_or_ids") val urlsOrIds: List<String> = emptyList(),
)

@Serializable
data class VerificationLink(
    val label: String = "",
    val url: String = "",
)

@Serializable
data class BooruMatchItem(
    val engine: String = "",
    @SerialName("post_url") val postUrl: String = "",
    @SerialName("source_url") val sourceUrl: String = "",
    @SerialName("preview_url") val previewUrl: String = "",
    val artist: String = "",
    val character: String = "",
    val copyright: String = "",
)

@Serializable
data class AnimeMatchItem(
    val engine: String = "",
    val title: String = "",
    val similarity: Double = 0.0,
    @SerialName("source_url") val sourceUrl: String = "",
    @SerialName("preview_url") val previewUrl: String = "",
)

@Serializable
data class Stage1Result(
    val sha256: String = "",
    val cached: Boolean = false,
    @SerialName("cache_match_type") val cacheMatchType: String = "",
    @SerialName("model_used") val modelUsed: String = "",
    @SerialName("media_type") val mediaType: String = "",
    @SerialName("ai_probability_note") val aiProbabilityNote: String = "",
    val summary: String = "",
    val characters: List<AiCharacterCandidate> = emptyList(),
    @SerialName("ocr_clues") val ocrClues: AiOcrClues = AiOcrClues(),
    @SerialName("danbooru_tags") val danbooruTags: List<String> = emptyList(),
    @SerialName("suggested_queries") val suggestedQueries: List<String> = emptyList(),
    @SerialName("verification_links") val verificationLinks: List<VerificationLink> = emptyList(),
    @SerialName("booru_matches") val booruMatches: List<BooruMatchItem> = emptyList(),
    @SerialName("anime_matches") val animeMatches: List<AnimeMatchItem> = emptyList(),
)

@Serializable
data class GroundedSourceLink(
    val title: String = "",
    val url: String = "",
)

@Serializable
data class Stage2Result(
    val sha256: String = "",
    val cached: Boolean = false,
    @SerialName("model_used") val modelUsed: String = "",
    @SerialName("google_search_grounded") val googleSearchGrounded: Boolean = false,
    @SerialName("analysis_markdown") val analysisMarkdown: String = "",
    @SerialName("verified_sources") val verifiedSources: List<GroundedSourceLink> = emptyList(),
)

@Serializable
data class RelaySearchMatchItem(
    val title: String = "",
    val author: String = "",
    val similarity: Double? = null,
    @SerialName("similarity_text") val similarityText: String = "",
    val thumbnail: String = "",
    @SerialName("preview_url") val previewUrl: String = "",
    @SerialName("source_url") val sourceUrl: String = "",
    val urls: List<String> = emptyList(),
)

@Serializable
data class RelayEngineResult(
    val engine: String = "",
    val ok: Boolean = false,
    val error: String = "",
    val items: List<RelaySearchMatchItem> = emptyList(),
)

@Serializable
data class ProxyRelayResponse(
    val results: List<RelayEngineResult> = emptyList(),
)

data class TrackedResponse<T>(
    val data: T,
    val trafficBytes: Long,
)

class TracerServerClient(private val sshTunnel: OnDemandSshTunnel) {

    private val json = Json {
        ignoreUnknownKeys = true
        coerceInputValues = true
    }

    private val httpClient = OkHttpClient.Builder()
        .connectTimeout(20, TimeUnit.SECONDS)
        .readTimeout(110, TimeUnit.SECONDS)
        .writeTimeout(40, TimeUnit.SECONDS)
        .build()

    private suspend fun resolveBaseUrl(
        settings: ServerConnectionSettings,
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): String = when (settings.connectionMode) {
        ConnectionMode.SSH_TUNNEL -> sshTunnel.ensureTunnelUrl(settings, onNewHostKeyDiscovered)
        ConnectionMode.LOCAL_FORWARDED_PORT -> settings.localForwardedUrl.trimEnd('/')
        ConnectionMode.DIRECT_HTTP -> settings.directHttpUrl.trimEnd('/')
    }

    private fun Request.Builder.applyAuth(settings: ServerConnectionSettings): Request.Builder {
        val token = settings.apiToken.trim()
        if (token.isNotEmpty()) {
            header("Authorization", "Bearer $token")
        }
        return this
    }

    suspend fun checkHealth(
        settings: ServerConnectionSettings,
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): TrackedResponse<HealthResponse> = withContext(Dispatchers.IO) {
        val base = resolveBaseUrl(settings, onNewHostKeyDiscovered)
        val req = Request.Builder()
            .url("$base/api/v1/health")
            .applyAuth(settings)
            .get()
            .build()
        executeJson(req) { json.decodeFromString(it) }
    }

    suspend fun runFastTriage(
        settings: ServerConnectionSettings,
        imageFile: File,
        forceRefresh: Boolean = false,
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): TrackedResponse<Stage1Result> = withContext(Dispatchers.IO) {
        val base = resolveBaseUrl(settings, onNewHostKeyDiscovered)
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart(
                "image",
                imageFile.name,
                imageFile.asRequestBody("image/jpeg".toMediaType()),
            )
            .addFormDataPart("force_refresh", forceRefresh.toString())
            .build()
        val req = Request.Builder()
            .url("$base/api/v1/ai/fast-triage")
            .applyAuth(settings)
            .post(body)
            .build()
        executeJson(req, requestSizeHint = imageFile.length()) { json.decodeFromString(it) }
    }

    suspend fun runDeepSearch(
        settings: ServerConnectionSettings,
        imageFile: File,
        stage1Summary: String,
        forceRefresh: Boolean = false,
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): TrackedResponse<Stage2Result> = withContext(Dispatchers.IO) {
        val base = resolveBaseUrl(settings, onNewHostKeyDiscovered)
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart(
                "image",
                imageFile.name,
                imageFile.asRequestBody("image/jpeg".toMediaType()),
            )
            .addFormDataPart("stage1_summary", stage1Summary)
            .addFormDataPart("force_refresh", forceRefresh.toString())
            .build()
        val req = Request.Builder()
            .url("$base/api/v1/ai/deep-search")
            .applyAuth(settings)
            .post(body)
            .build()
        executeJson(req, requestSizeHint = imageFile.length()) { json.decodeFromString(it) }
    }

    suspend fun runProxyRelaySearch(
        settings: ServerConnectionSettings,
        imageFile: File,
        engines: String = "saucenao,tracemoe,iqdb",
        onNewHostKeyDiscovered: (suspend (String) -> Unit)? = null,
    ): TrackedResponse<ProxyRelayResponse> = withContext(Dispatchers.IO) {
        val base = resolveBaseUrl(settings, onNewHostKeyDiscovered)
        val body = MultipartBody.Builder()
            .setType(MultipartBody.FORM)
            .addFormDataPart(
                "image",
                imageFile.name,
                imageFile.asRequestBody("image/jpeg".toMediaType()),
            )
            .addFormDataPart("engines", engines)
            .build()
        val req = Request.Builder()
            .url("$base/api/v1/proxy-search")
            .applyAuth(settings)
            .post(body)
            .build()
        executeJson(req, requestSizeHint = imageFile.length()) { json.decodeFromString(it) }
    }

    private inline fun <T> executeJson(
        request: Request,
        requestSizeHint: Long = 0L,
        decode: (String) -> T,
    ): TrackedResponse<T> {
        httpClient.newCall(request).execute().use { resp ->
            val rawBody = resp.body?.string().orEmpty()
            val headerBytes = resp.header("X-Traffic-Bytes")?.toLongOrNull()
            val traffic = headerBytes ?: (requestSizeHint + rawBody.toByteArray().size)
            if (!resp.isSuccessful) {
                throw IOException("服务器返回 HTTP ${resp.code}: ${rawBody.take(260)}")
            }
            return TrackedResponse(data = decode(rawBody), trafficBytes = traffic)
        }
    }
}
