package com.ascrovo.acgtracer.data

import android.content.Context
import androidx.datastore.core.DataStore
import androidx.datastore.preferences.core.Preferences
import androidx.datastore.preferences.core.booleanPreferencesKey
import androidx.datastore.preferences.core.edit
import androidx.datastore.preferences.core.longPreferencesKey
import androidx.datastore.preferences.core.stringPreferencesKey
import androidx.datastore.preferences.preferencesDataStore
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.map
import kotlinx.serialization.json.Json

private val Context.dataStore: DataStore<Preferences> by preferencesDataStore(name = "acg_tracer_prefs")

object RelaySafetyPolicy {
    /**
     * Returns true when the server relay switch must be automatically turned off
     * because the phone already has an active VPN or system proxy.
     */
    fun shouldAutoDisableRelay(
        vpnOrProxyActive: Boolean,
        autoDisableOnVpn: Boolean,
        relayCurrentlyEnabled: Boolean,
    ): Boolean = relayCurrentlyEnabled && autoDisableOnVpn && vpnOrProxyActive
}

class SettingsRepository(private val context: Context) {

    private val json = Json {
        ignoreUnknownKeys = true
        encodeDefaults = true
    }

    private object Keys {
        val SITES_JSON = stringPreferencesKey("search_sites_json")
        val SERVER_SETTINGS_JSON = stringPreferencesKey("server_settings_json")
        val AUTO_DISABLE_ON_VPN = booleanPreferencesKey("auto_disable_on_vpn")
        val AUTO_DISABLE_ON_BG = booleanPreferencesKey("auto_disable_on_bg")
        val TOTAL_TRAFFIC_BYTES = longPreferencesKey("total_traffic_bytes")
        val SKIP_WEB_ON_FILENAME_MATCH = booleanPreferencesKey("skip_web_on_filename_match")
        val ENRICH_FILENAME_METADATA = booleanPreferencesKey("enrich_filename_metadata")
        val PREFER_NATIVE_APP = booleanPreferencesKey("prefer_native_app")
        val PREFERRED_PIXIV_PACKAGE = stringPreferencesKey("preferred_pixiv_package")
        val SOCIAL_ACCOUNT_JSON = stringPreferencesKey("social_account_json")
        val THEME_MODE = stringPreferencesKey("app_theme_mode")
        val SAUCENAO_API_KEY = stringPreferencesKey("saucenao_api_key")
    }

    val searchSitesFlow: Flow<List<SearchSiteConfig>> = context.dataStore.data.map { prefs ->
        val raw = prefs[Keys.SITES_JSON]
        if (raw.isNullOrBlank()) {
            DefaultSearchSites.builtInSites()
        } else {
            runCatching {
                val decoded = json.decodeFromString<List<SearchSiteConfig>>(raw)
                DefaultSearchSites.mergeWithBuiltIns(decoded)
            }.getOrElse { DefaultSearchSites.builtInSites() }
        }
    }

    val serverSettingsFlow: Flow<ServerConnectionSettings> = context.dataStore.data.map { prefs ->
        val raw = prefs[Keys.SERVER_SETTINGS_JSON]
        if (raw.isNullOrBlank()) {
            ServerConnectionSettings()
        } else {
            runCatching {
                decryptServerSecrets(json.decodeFromString<ServerConnectionSettings>(raw))
            }.getOrElse { ServerConnectionSettings() }
        }
    }

    val relayPreferencesFlow: Flow<RelaySettings> = context.dataStore.data.map { prefs ->
        RelaySettings(
            serverRelayEnabled = false,
            autoDisableOnVpn = prefs[Keys.AUTO_DISABLE_ON_VPN] ?: true,
            autoDisableOnBackground = prefs[Keys.AUTO_DISABLE_ON_BG] ?: true,
            sessionTrafficBytes = 0L,
            totalTrafficBytes = prefs[Keys.TOTAL_TRAFFIC_BYTES] ?: 0L,
        )
    }

    val filenameMatchSettingsFlow: Flow<FilenameMatchSettings> = context.dataStore.data.map { prefs ->
        FilenameMatchSettings(
            skipWebSearchOnMatch = prefs[Keys.SKIP_WEB_ON_FILENAME_MATCH] ?: true,
            enrichMetadataOnline = prefs[Keys.ENRICH_FILENAME_METADATA] ?: true,
        )
    }

    val appLaunchSettingsFlow: Flow<AppLaunchSettings> = context.dataStore.data.map { prefs ->
        AppLaunchSettings(
            preferNativeApp = prefs[Keys.PREFER_NATIVE_APP] ?: true,
            preferredPixivPackage = prefs[Keys.PREFERRED_PIXIV_PACKAGE].orEmpty(),
        )
    }

    val socialAccountSettingsFlow: Flow<SocialAccountSettings> = context.dataStore.data.map { prefs ->
        val raw = prefs[Keys.SOCIAL_ACCOUNT_JSON]
        if (raw.isNullOrBlank()) {
            SocialAccountSettings()
        } else {
            runCatching {
                val decoded = json.decodeFromString<SocialAccountSettings>(raw)
                decoded.copy(pixivPhpSessId = CredentialVault.decrypt(decoded.pixivPhpSessId))
            }.getOrElse { SocialAccountSettings() }
        }
    }

    val themeModeFlow: Flow<AppThemeMode> = context.dataStore.data.map { prefs ->
        AppThemeMode.fromStorageKey(prefs[Keys.THEME_MODE])
    }

    val sauceNaoSettingsFlow: Flow<SauceNaoSettings> = context.dataStore.data.map { prefs ->
        SauceNaoSettings(apiKey = CredentialVault.decrypt(prefs[Keys.SAUCENAO_API_KEY].orEmpty()))
    }

    private fun encryptServerSecrets(s: ServerConnectionSettings): ServerConnectionSettings = s.copy(
        sshPassword = CredentialVault.encrypt(s.sshPassword),
        sshPrivateKey = CredentialVault.encrypt(s.sshPrivateKey),
        sshPassphrase = CredentialVault.encrypt(s.sshPassphrase),
        apiToken = CredentialVault.encrypt(s.apiToken),
    )

    private fun decryptServerSecrets(s: ServerConnectionSettings): ServerConnectionSettings = s.copy(
        sshPassword = CredentialVault.decrypt(s.sshPassword),
        sshPrivateKey = CredentialVault.decrypt(s.sshPrivateKey),
        sshPassphrase = CredentialVault.decrypt(s.sshPassphrase),
        apiToken = CredentialVault.decrypt(s.apiToken),
    )

    suspend fun saveSearchSites(sites: List<SearchSiteConfig>) {
        val normalized = sites.mapIndexed { idx, s -> s.copy(order = idx) }
        context.dataStore.edit { prefs ->
            prefs[Keys.SITES_JSON] = json.encodeToString(normalized)
        }
    }

    suspend fun resetBuiltInSites() {
        context.dataStore.edit { prefs ->
            prefs[Keys.SITES_JSON] = json.encodeToString(DefaultSearchSites.builtInSites())
        }
    }

    suspend fun saveServerSettings(settings: ServerConnectionSettings) {
        context.dataStore.edit { prefs ->
            prefs[Keys.SERVER_SETTINGS_JSON] = json.encodeToString(encryptServerSecrets(settings))
        }
    }

    suspend fun updateTrustedHostKey(hostKeyBase64: String) {
        context.dataStore.edit { prefs ->
            val current = prefs[Keys.SERVER_SETTINGS_JSON]?.let {
                runCatching { json.decodeFromString<ServerConnectionSettings>(it) }.getOrNull()
            } ?: ServerConnectionSettings()
            prefs[Keys.SERVER_SETTINGS_JSON] = json.encodeToString(current.copy(trustedHostKeyBase64 = hostKeyBase64))
        }
    }

    suspend fun saveRelaySafetyFlags(autoDisableOnVpn: Boolean, autoDisableOnBackground: Boolean) {
        context.dataStore.edit { prefs ->
            prefs[Keys.AUTO_DISABLE_ON_VPN] = autoDisableOnVpn
            prefs[Keys.AUTO_DISABLE_ON_BG] = autoDisableOnBackground
        }
    }

    suspend fun saveFilenameMatchSettings(skipWebSearchOnMatch: Boolean, enrichMetadataOnline: Boolean) {
        context.dataStore.edit { prefs ->
            prefs[Keys.SKIP_WEB_ON_FILENAME_MATCH] = skipWebSearchOnMatch
            prefs[Keys.ENRICH_FILENAME_METADATA] = enrichMetadataOnline
        }
    }

    suspend fun saveAppLaunchSettings(preferNativeApp: Boolean, preferredPixivPackage: String) {
        context.dataStore.edit { prefs ->
            prefs[Keys.PREFER_NATIVE_APP] = preferNativeApp
            prefs[Keys.PREFERRED_PIXIV_PACKAGE] = preferredPixivPackage.trim()
        }
    }

    suspend fun saveSocialAccountSettings(settings: SocialAccountSettings) {
        val protectedSettings = settings.copy(
            pixivPhpSessId = CredentialVault.encrypt(settings.pixivPhpSessId),
        )
        context.dataStore.edit { prefs ->
            prefs[Keys.SOCIAL_ACCOUNT_JSON] = json.encodeToString(protectedSettings)
        }
    }

    suspend fun saveThemeMode(mode: AppThemeMode) {
        context.dataStore.edit { prefs ->
            prefs[Keys.THEME_MODE] = mode.storageKey
        }
    }

    suspend fun saveSauceNaoSettings(settings: SauceNaoSettings) {
        val normalized = SauceNaoKeySupport.normalizeApiKey(settings.apiKey)
        context.dataStore.edit { prefs ->
            prefs[Keys.SAUCENAO_API_KEY] = CredentialVault.encrypt(normalized)
        }
    }

    suspend fun addTrafficBytes(bytes: Long) {
        if (bytes <= 0L) return
        context.dataStore.edit { prefs ->
            val prev = prefs[Keys.TOTAL_TRAFFIC_BYTES] ?: 0L
            prefs[Keys.TOTAL_TRAFFIC_BYTES] = prev + bytes
        }
    }
}
