package com.ascrovo.acgtracer.data

import kotlinx.serialization.Serializable

@Serializable
enum class UploadStrategy {
    /** Inject image into page <input type="file"> via JS DataTransfer + onShowFileChooser auto-feed. */
    DOM_FILE_INPUT_INJECT,

    /** Submit an in-page HTML multipart/form-data form directly to postActionUrl. */
    DIRECT_MULTIPART_POST,

    /** Open custom URL (or keyword search template using {query}). */
    CUSTOM_URL_TEMPLATE,
}

@Serializable
data class SearchSiteConfig(
    val id: String,
    val name: String,
    val url: String,
    val enabled: Boolean = true,
    val order: Int = 0,
    val isBuiltIn: Boolean = false,
    val badge: String = "",
    val uploadStrategy: UploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
    val postActionUrl: String = "",
    val fileFieldName: String = "file",
    val inputSelector: String = "",
    val preClickSelector: String = "",
    val autoSubmitForm: Boolean = true,
    val lazyOnSelect: Boolean = false,
    val extraFields: Map<String, String> = emptyMap(),
)

@Serializable
enum class ConnectionMode {
    SSH_TUNNEL,
    LOCAL_FORWARDED_PORT,
    DIRECT_HTTP,
}

@Serializable
enum class SshAuthType {
    PASSWORD,
    PRIVATE_KEY,
}

@Serializable
data class ServerConnectionSettings(
    val connectionMode: ConnectionMode = ConnectionMode.SSH_TUNNEL,
    val sshHost: String = "",
    val sshPort: Int = 22,
    val sshUsername: String = "root",
    val sshAuthType: SshAuthType = SshAuthType.PASSWORD,
    val sshPassword: String = "",
    val sshPrivateKey: String = "",
    val sshPassphrase: String = "",
    val trustedHostKeyBase64: String = "",
    val remoteTargetHost: String = "127.0.0.1",
    val remoteTargetPort: Int = 8090,
    val localForwardedUrl: String = "http://127.0.0.1:8090",
    val directHttpUrl: String = "",
    val apiToken: String = "",
)

@Serializable
data class RelaySettings(
    val serverRelayEnabled: Boolean = false,
    val autoDisableOnVpn: Boolean = true,
    val autoDisableOnBackground: Boolean = true,
    val sessionTrafficBytes: Long = 0L,
    val totalTrafficBytes: Long = 0L,
)

@Serializable
data class FilenameMatchSettings(
    val skipWebSearchOnMatch: Boolean = true,
    val enrichMetadataOnline: Boolean = true,
)

@Serializable
data class AppLaunchSettings(
    val preferNativeApp: Boolean = true,
    val preferredPixivPackage: String = "",
)

@Serializable
data class SauceNaoSettings(
    val apiKey: String = "",
) {
    val isConfigured: Boolean
        get() = SauceNaoKeySupport.normalizeApiKey(apiKey).isNotEmpty()
}

@Serializable
enum class AppThemeMode(val storageKey: String, val label: String) {
    SYSTEM("system", "跟随系统"),
    LIGHT("light", "日间模式"),
    DARK("dark", "夜间模式");

    companion object {
        fun fromStorageKey(raw: String?): AppThemeMode = when (raw?.trim()?.lowercase()) {
            LIGHT.storageKey -> LIGHT
            DARK.storageKey -> DARK
            else -> SYSTEM
        }

        fun resolveIsDark(mode: AppThemeMode, systemDark: Boolean): Boolean = when (mode) {
            SYSTEM -> systemDark
            LIGHT -> false
            DARK -> true
        }

        fun nextQuickToggleMode(mode: AppThemeMode, currentlyDark: Boolean): AppThemeMode =
            if (currentlyDark) LIGHT else DARK
    }
}

@Serializable
data class SocialAccountSettings(
    val pixivPhpSessId: String = "",
    val pixivAccountName: String = "",
    val pixivUserId: String = "",
    val xLoggedIn: Boolean = false,
    val xAccountHandle: String = "",
    val autoCheckFollowStatus: Boolean = true,
) {
    val isPixivLinked: Boolean
        get() = pixivPhpSessId.isNotBlank()

    val isXLinked: Boolean
        get() = xLoggedIn
}

object DefaultSearchSites {
    fun builtInSites(): List<SearchSiteConfig> = listOf(
        SearchSiteConfig(
            id = "saucenao",
            name = "SauceNAO",
            url = "https://saucenao.com/",
            enabled = true,
            order = 0,
            isBuiltIn = true,
            badge = "插画首选",
            uploadStrategy = UploadStrategy.DIRECT_MULTIPART_POST,
            postActionUrl = "https://saucenao.com/search.php",
            fileFieldName = "file",
            inputSelector = "input[name='file'], #fileInput, input[type='file']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "ascii2d",
            name = "Ascii2d",
            url = "https://ascii2d.net/",
            enabled = true,
            order = 1,
            isBuiltIn = true,
            badge = "抗裁剪",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            fileFieldName = "file",
            inputSelector = "input[type='file']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "google_lens",
            name = "Google识图",
            url = "https://lens.google.com/",
            enabled = true,
            order = 2,
            isBuiltIn = true,
            badge = "全网/梗图",
            uploadStrategy = UploadStrategy.DIRECT_MULTIPART_POST,
            postActionUrl = "https://lens.google.com/v3/upload?hl=zh-CN",
            fileFieldName = "encoded_image",
            inputSelector = "input[type='file']",
            preClickSelector = "[aria-label*='图片'], [aria-label*='image' i], div[data-ved] svg",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "yandex",
            name = "Yandex",
            url = "https://yandex.com/images/",
            enabled = true,
            order = 3,
            isBuiltIn = true,
            badge = "局部/人脸",
            uploadStrategy = UploadStrategy.DIRECT_MULTIPART_POST,
            postActionUrl = "https://yandex.com/images/touch/search?rpt=imageview",
            fileFieldName = "upfile",
            inputSelector = "input[type='file']",
            preClickSelector = "button[aria-label*='image' i], .input__cbir-button, button[class*='cbir']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "tracemoe",
            name = "Trace.moe",
            url = "https://trace.moe/",
            enabled = true,
            order = 4,
            isBuiltIn = true,
            badge = "番剧截图",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[type='file']",
            autoSubmitForm = false,
        ),
        SearchSiteConfig(
            id = "soutubot",
            name = "搜图Bot",
            url = "https://soutubot.moe/",
            enabled = true,
            order = 5,
            isBuiltIn = true,
            badge = "漫画/本子",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[type='file']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "animetrace",
            name = "AnimeTrace",
            url = "https://www.animetrace.com/",
            enabled = true,
            order = 6,
            isBuiltIn = true,
            badge = "识别角色",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[type='file']",
            autoSubmitForm = false,
        ),
        SearchSiteConfig(
            id = "iqdb",
            name = "Iqdb",
            url = "https://iqdb.org/",
            enabled = false,
            order = 7,
            isBuiltIn = true,
            badge = "图站聚合",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[name='file'], input[type='file']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "iqdb_3d",
            name = "3D Iqdb",
            url = "https://3d.iqdb.org/",
            enabled = false,
            order = 8,
            isBuiltIn = true,
            badge = "Cosplay",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[name='file'], input[type='file']",
            autoSubmitForm = true,
        ),
        SearchSiteConfig(
            id = "bing_visual",
            name = "必应识图",
            url = "https://www.bing.com/visualsearch",
            enabled = false,
            order = 9,
            isBuiltIn = true,
            badge = "免梯通用",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "#sbi_file, input[type='file']",
            autoSubmitForm = false,
        ),
        SearchSiteConfig(
            id = "ehentai",
            name = "E-Hentai",
            url = "https://e-hentai.org/",
            enabled = false,
            order = 10,
            isBuiltIn = true,
            badge = "本子/同人",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[name='sfile'], input[type='file']",
            preClickSelector = "a[onclick*='toggle_filesearch']",
            autoSubmitForm = true,
            lazyOnSelect = true,
        ),
        SearchSiteConfig(
            id = "copyseeker",
            name = "Copyseeker",
            url = "https://copyseeker.net/",
            enabled = false,
            order = 11,
            isBuiltIn = true,
            badge = "反向追源",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[type='file']",
            autoSubmitForm = false,
            lazyOnSelect = true,
        ),
        SearchSiteConfig(
            id = "baidu_image",
            name = "百度识图",
            url = "https://graph.baidu.com/pcpage/index?tpl_from=pc",
            enabled = false,
            order = 12,
            isBuiltIn = true,
            badge = "免梯通用",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            inputSelector = "input[type='file']",
            autoSubmitForm = false,
            lazyOnSelect = true,
        ),
    )

    fun mergeWithBuiltIns(saved: List<SearchSiteConfig>): List<SearchSiteConfig> {
        if (saved.isEmpty()) return builtInSites()
        val builtInMap = builtInSites().associateBy { it.id }
        val refreshedSaved = saved.map { existing ->
            val latest = builtInMap[existing.id]
            if (existing.isBuiltIn && latest != null) {
                latest.copy(
                    enabled = existing.enabled,
                    order = existing.order,
                    lazyOnSelect = existing.lazyOnSelect,
                )
            } else {
                existing
            }
        }
        val existingIds = refreshedSaved.mapTo(mutableSetOf()) { it.id }
        val maxOrder = refreshedSaved.maxOfOrNull { it.order } ?: -1
        val missingBuiltIns = builtInSites()
            .filter { it.id !in existingIds }
            .mapIndexed { idx, site -> site.copy(order = maxOrder + 1 + idx) }
        return (refreshedSaved + missingBuiltIns).sortedBy { it.order }
    }
}
