package com.ascrovo.acgtracer.data

import java.net.URLEncoder

/**
 * Shared SauceNAO API Key guidance and runtime wiring for every client surface.
 *
 * The Android client performs SauceNAO searches through a WebView multipart form post, so a
 * configured key is injected both into the form action URL and as a hidden `api_key` field.
 * Keeping the URL and wording here makes the settings card, empty-state hint and unit tests
 * agree on the exact official pages and quota caveats.
 */
object SauceNaoKeySupport {

    const val ACCOUNT_URL = "https://saucenao.com/user.php"
    const val API_PAGE_URL = "https://saucenao.com/user.php?page=search-api"

    val guideSteps: List<String> = listOf(
        "访问 https://saucenao.com/user.php 注册或登录 SauceNAO 账号",
        "打开 API 页面 https://saucenao.com/user.php?page=search-api，复制页面上的 API Key",
        "回到本应用，把 API Key 粘贴到上方输入框并保存",
    )

    const val FREE_QUOTA_HINT =
        "提示：未配置 Key 时使用 SauceNAO 网页匿名额度；免费账号有每 30 秒及每日请求额度限制" +
            "（约 4 次/30 秒、100 次/天，以 API 页面实时显示为准），额度用尽后可切换其他引擎或稍后重试。"

    const val UNCONFIGURED_HINT =
        "当前未配置 SauceNAO API Key，将使用较少的匿名额度。" +
            "注册 / 登录后打开 API 页面复制 Key，再到「设置」粘贴保存即可提升每 30 秒及每日额度。"

    fun normalizeApiKey(raw: String): String =
        raw.replace("\r", "").replace("\n", "").trim()

    /**
     * Returns a copy of [sites] with the key attached to the built-in SauceNAO site only.
     * Blank keys are a no-op so callers can pass the persisted setting directly.
     */
    fun applyToSites(sites: List<SearchSiteConfig>, rawApiKey: String): List<SearchSiteConfig> {
        val key = normalizeApiKey(rawApiKey)
        if (key.isEmpty()) return sites
        val encodedKey = URLEncoder.encode(key, Charsets.UTF_8.name())
        return sites.map { site ->
            if (site.id != "saucenao") {
                site
            } else {
                val baseAction = site.postActionUrl.ifBlank { "https://saucenao.com/search.php" }
                val actionWithKey = when {
                    Regex("[?&]api_key=", RegexOption.IGNORE_CASE).containsMatchIn(baseAction) ->
                        Regex("([?&])api_key=[^&]*").replace(baseAction) { match ->
                            "${match.groupValues[1]}api_key=$encodedKey"
                        }
                    baseAction.contains("?") -> "$baseAction&api_key=$encodedKey"
                    else -> "$baseAction?api_key=$encodedKey"
                }
                site.copy(
                    postActionUrl = actionWithKey,
                    extraFields = site.extraFields + ("api_key" to key),
                )
            }
        }
    }
}
