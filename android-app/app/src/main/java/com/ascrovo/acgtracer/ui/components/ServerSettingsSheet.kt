package com.ascrovo.acgtracer.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.ascrovo.acgtracer.data.AppLaunchSettings
import com.ascrovo.acgtracer.data.AppThemeMode
import com.ascrovo.acgtracer.data.ConnectionMode
import com.ascrovo.acgtracer.data.FilenameMatchSettings
import com.ascrovo.acgtracer.data.SauceNaoKeySupport
import com.ascrovo.acgtracer.data.SauceNaoSettings
import com.ascrovo.acgtracer.data.ServerConnectionSettings
import com.ascrovo.acgtracer.data.SocialAccountSettings
import com.ascrovo.acgtracer.data.SshAuthType
import com.ascrovo.acgtracer.network.ProxyVpnStatus
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import com.ascrovo.acgtracer.util.SocialPlatform

@Composable
fun ServerSettingsSheet(
    serverSettings: ServerConnectionSettings,
    filenameMatchSettings: FilenameMatchSettings,
    appLaunchSettings: AppLaunchSettings = AppLaunchSettings(),
    socialAccountSettings: SocialAccountSettings = SocialAccountSettings(),
    sauceNaoSettings: SauceNaoSettings = SauceNaoSettings(),
    themeMode: AppThemeMode = AppThemeMode.SYSTEM,
    onSelectThemeMode: (AppThemeMode) -> Unit = {},
    pixivVerifyLoading: Boolean = false,
    pixivVerifyMessage: String? = null,
    relayEnabled: Boolean,
    autoDisableOnVpn: Boolean,
    autoDisableOnBackground: Boolean,
    sessionTrafficBytes: Long,
    totalTrafficBytes: Long,
    proxyVpnStatus: ProxyVpnStatus,
    healthCheckLoading: Boolean,
    healthCheckMessage: String?,
    onDismiss: () -> Unit,
    onSaveServerSettings: (ServerConnectionSettings) -> Unit,
    onSaveFilenameMatchSettings: (skipWeb: Boolean, enrichOnline: Boolean) -> Unit,
    onSaveAppLaunchSettings: (preferNativeApp: Boolean, preferredPixivPackage: String) -> Unit = { _, _ -> },
    onSaveSauceNaoSettings: (SauceNaoSettings) -> Unit = {},
    onOpenSocialLogin: (SocialPlatform) -> Unit = {},
    onVerifyAndSavePixivCookie: (String) -> Unit = {},
    onDisconnectSocial: (SocialPlatform) -> Unit = {},
    onToggleAutoCheckFollow: (Boolean) -> Unit = {},
    onToggleRelay: (Boolean) -> Unit,
    onSaveSafetyFlags: (autoVpn: Boolean, autoBg: Boolean) -> Unit,
    onResetSessionTraffic: () -> Unit,
    onTestConnection: (ServerConnectionSettings) -> Unit,
) {
    val context = LocalContext.current
    val detectedPixivApps = remember(context) { ExternalAppLauncher.detectInstalledPixivApps(context) }
    val clipboardManager = remember(context) {
        context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
    }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var draft by remember(serverSettings) { mutableStateOf(serverSettings) }
    var draftPort by remember(serverSettings) { mutableStateOf(serverSettings.sshPort.toString()) }
    var draftRemotePort by remember(serverSettings) { mutableStateOf(serverSettings.remoteTargetPort.toString()) }
    var manualPixivCookie by remember { mutableStateOf("") }
    var draftSauceNaoKey by remember(sauceNaoSettings.apiKey) { mutableStateOf(sauceNaoSettings.apiKey) }
    var sauceNaoGuideExpanded by remember { mutableStateOf(false) }

    fun openSauceNaoPage(url: String) {
        // SauceNAO guidance is a normal web page: always hand it to the external browser.
        openExternalUrl(context = context, url = url, preferNativeApp = false)
    }

    fun buildCurrentDraft(): ServerConnectionSettings = draft.copy(
        sshPort = draftPort.toIntOrNull() ?: 22,
        remoteTargetPort = draftRemotePort.toIntOrNull() ?: 8090,
    )

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp)
                .padding(bottom = 28.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                text = "服务器连接与流量防误耗设置",
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
            )

            // App Theme Mode (Day / Night / System)
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "界面主题（日 / 夜间模式）",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        text = "支持跟随系统自动切换，或手动锁定日间 / 夜间模式（网页直传过渡页同步适配）",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        AppThemeMode.entries.forEach { mode ->
                            FilterChip(
                                selected = themeMode == mode,
                                onClick = { onSelectThemeMode(mode) },
                                label = { Text(mode.label, maxLines = 1, softWrap = false) },
                            )
                        }
                    }
                }
            }

            // SauceNAO API Key card: key entry + inline guide + one-tap external browser pages
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "🔑 SauceNAO API Key（可选，提升搜索额度）",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                            modifier = Modifier.weight(1f),
                        )
                        Text(
                            text = if (SauceNaoSettings(draftSauceNaoKey).isConfigured) "已配置" else "未配置（匿名额度）",
                            style = MaterialTheme.typography.labelSmall,
                            color = if (SauceNaoSettings(draftSauceNaoKey).isConfigured) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                MaterialTheme.colorScheme.onSurfaceVariant
                            },
                        )
                    }
                    Text(
                        text = SauceNaoKeySupport.FREE_QUOTA_HINT,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedTextField(
                            value = draftSauceNaoKey,
                            onValueChange = { draftSauceNaoKey = SauceNaoKeySupport.normalizeApiKey(it) },
                            label = { Text("SauceNAO API Key") },
                            placeholder = { Text("粘贴从 API 页面复制的 Key") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = {
                                onSaveSauceNaoSettings(SauceNaoSettings(apiKey = draftSauceNaoKey))
                                Toast.makeText(context, "SauceNAO API Key 已保存", Toast.LENGTH_SHORT).show()
                            },
                            enabled = SauceNaoKeySupport.normalizeApiKey(draftSauceNaoKey) !=
                                SauceNaoKeySupport.normalizeApiKey(sauceNaoSettings.apiKey),
                        ) {
                            Text("保存", maxLines = 1, softWrap = false)
                        }
                    }
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedButton(
                            onClick = { openSauceNaoPage(SauceNaoKeySupport.API_PAGE_URL) },
                            contentPadding = PaddingValues(horizontal = 12.dp, vertical = 8.dp),
                        ) {
                            Icon(
                                imageVector = TracerIcons.OpenInNew,
                                contentDescription = null,
                                modifier = Modifier.size(16.dp),
                            )
                            Spacer(Modifier.width(6.dp))
                            Text("打开 SauceNAO API 页面", maxLines = 1, softWrap = false)
                        }
                        TextButton(
                            onClick = {
                                val pasted = runCatching {
                                    clipboardManager?.primaryClip
                                        ?.takeIf { it.itemCount > 0 }
                                        ?.getItemAt(0)
                                        ?.coerceToText(context)
                                        ?.toString()
                                        .orEmpty()
                                }.getOrDefault("")
                                val normalized = SauceNaoKeySupport.normalizeApiKey(pasted)
                                if (normalized.isNotEmpty()) {
                                    draftSauceNaoKey = normalized
                                } else {
                                    Toast.makeText(context, "剪贴板没有可用的 API Key", Toast.LENGTH_SHORT).show()
                                }
                            },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text("从剪贴板粘贴", maxLines = 1, softWrap = false)
                        }
                    }
                    if (!SauceNaoSettings(draftSauceNaoKey).isConfigured) {
                        Surface(
                            shape = RoundedCornerShape(12.dp),
                            color = MaterialTheme.colorScheme.secondaryContainer.copy(alpha = 0.55f),
                            modifier = Modifier.fillMaxWidth(),
                        ) {
                            Column(
                                modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Text(
                                    text = SauceNaoKeySupport.UNCONFIGURED_HINT,
                                    style = MaterialTheme.typography.bodySmall,
                                )
                                Text(
                                    text = "获取 SauceNAO API Key（3 步）",
                                    style = MaterialTheme.typography.labelMedium,
                                    fontWeight = FontWeight.SemiBold,
                                )
                                SauceNaoKeySupport.guideSteps.forEachIndexed { idx, step ->
                                    Text(
                                        text = "${idx + 1}. $step",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    )
                                }
                            }
                        }
                    }
                    FlowRow(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        TextButton(
                            onClick = { openSauceNaoPage(SauceNaoKeySupport.ACCOUNT_URL) },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text("注册 / 登录账号", maxLines = 1, softWrap = false)
                        }
                        TextButton(
                            onClick = { sauceNaoGuideExpanded = !sauceNaoGuideExpanded },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                        ) {
                            Text(
                                text = if (sauceNaoGuideExpanded) "收起获取步骤" else "如何获取 API Key？",
                                maxLines = 1,
                                softWrap = false,
                            )
                        }
                    }
                    if (sauceNaoGuideExpanded) {
                        Column(
                            modifier = Modifier
                                .fillMaxWidth()
                                .padding(horizontal = 4.dp),
                            verticalArrangement = Arrangement.spacedBy(4.dp),
                        ) {
                            Text(
                                text = "获取步骤（详细）",
                                style = MaterialTheme.typography.labelMedium,
                                fontWeight = FontWeight.SemiBold,
                            )
                            SauceNaoKeySupport.guideSteps.forEachIndexed { idx, step ->
                                Text(
                                    text = "${idx + 1}. $step",
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            Text(
                                text = "打开页面后保持在浏览器中，复制显示的一串字母数字 Key，再回到本应用粘贴并点「保存」即可生效。",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }

            // Emergency Server Relay & VPN Safety Card
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = if (relayEnabled) {
                        MaterialTheme.colorScheme.errorContainer
                    } else {
                        MaterialTheme.colorScheme.surfaceContainerLow
                    },
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "服务端代理中转识图（应急开关）",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        text = "手机当前网络状态：${if (proxyVpnStatus.isAnyProxyOrVpnActive) "已检测到本地代理 (${proxyVpnStatus.detail})" else "未检测到手机代理/VPN"}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("开启服务器代理中转识图", fontWeight = FontWeight.Medium)
                            Text(
                                text = "开启后主界面顶部将常驻强提醒横幅；日常请关闭",
                                style = MaterialTheme.typography.bodySmall,
                            )
                        }
                        Switch(checked = relayEnabled, onCheckedChange = onToggleRelay)
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("检测到手机开着代理/VPN时自动关闭", style = MaterialTheme.typography.bodyMedium)
                            Text("防止开着本地代理时误消耗服务器带宽流量", style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(
                            checked = autoDisableOnVpn,
                            onCheckedChange = { onSaveSafetyFlags(it, autoDisableOnBackground) },
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("退后台超过5分钟/重启后自动关闭", style = MaterialTheme.typography.bodyMedium)
                        }
                        Switch(
                            checked = autoDisableOnBackground,
                            onCheckedChange = { onSaveSafetyFlags(autoDisableOnVpn, it) },
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            text = "本次耗流 ${formatTrafficSize(sessionTrafficBytes)} · 历史累计 ${formatTrafficSize(totalTrafficBytes)}",
                            style = MaterialTheme.typography.labelMedium,
                        )
                        TextButton(onClick = onResetSessionTraffic) {
                            Text("清零本次")
                        }
                    }
                }
            }

            // Filename fast recognition preferences
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "⚡ 文件名极速识别",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("命中高置信度文件名时暂停网页搜图", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "识别到 Pixiv PID / drawn_by / 图站编号时优先展示出处卡片，省电省流量",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = filenameMatchSettings.skipWebSearchOnMatch,
                            onCheckedChange = {
                                onSaveFilenameMatchSettings(it, filenameMatchSettings.enrichMetadataOnline)
                            },
                        )
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("自动联网补全画师与作品/角色信息", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "命中 PID 或 32 位 MD5 时查 Safebooru/Danbooru/Pixiv 公开 JSON，并提取 Danbooru 原帖 (Pixiv/X) 与作者 ID",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = filenameMatchSettings.enrichMetadataOnline,
                            onCheckedChange = {
                                onSaveFilenameMatchSettings(filenameMatchSettings.skipWebSearchOnMatch, it)
                            },
                        )
                    }
                }
            }

            // Native App Wake-up preferences
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "🔗 链接直达与 App 唤醒",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("优先唤醒对应的本地 App", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "点击 Pixiv / X 等出处链接或网页内跳转时，优先唤醒 Pixiv Viewer / X 等客户端（未安装则自动回退浏览器）",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = appLaunchSettings.preferNativeApp,
                            onCheckedChange = {
                                onSaveAppLaunchSettings(it, appLaunchSettings.preferredPixivPackage)
                            },
                        )
                    }

                    if (appLaunchSettings.preferNativeApp) {
                        Text(
                            text = if (detectedPixivApps.isNotEmpty()) {
                                "已检测到的 Pixiv 客户端（默认优先 Pixiv Viewer）："
                            } else {
                                "未检测到独立 Pixiv 客户端（点击 P 站链接将交由系统默认方式打开）"
                            },
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        if (detectedPixivApps.isNotEmpty()) {
                            FlowRow(
                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                verticalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                FilterChip(
                                    selected = appLaunchSettings.preferredPixivPackage.isBlank(),
                                    onClick = { onSaveAppLaunchSettings(true, "") },
                                    label = {
                                        Text(
                                            text = "自动优先 Pixiv Viewer",
                                            maxLines = 1,
                                            softWrap = false,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    },
                                )
                                detectedPixivApps.forEach { app ->
                                    FilterChip(
                                        selected = appLaunchSettings.preferredPixivPackage == app.packageName,
                                        onClick = { onSaveAppLaunchSettings(true, app.packageName) },
                                        label = {
                                            Text(
                                                text = app.label,
                                                maxLines = 1,
                                                softWrap = false,
                                                overflow = TextOverflow.Ellipsis,
                                            )
                                        },
                                    )
                                }
                            }
                        }
                    }
                }
            }

            // Pixiv & X Account Linkage Card
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Text(
                        text = "👤 Pixiv / X 账号联动（关注检测与一键关注）",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        text = "凭据仅存于本机 WebView Cookie 与加密偏好存储，仅用于查询关注状态与执行你的点击关注。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("Pixiv 账号", fontWeight = FontWeight.Medium)
                            val pLabel = if (socialAccountSettings.isPixivLinked) {
                                buildString {
                                    append("已连接：")
                                    append(socialAccountSettings.pixivAccountName.ifBlank { "已认证账号" })
                                    if (socialAccountSettings.pixivUserId.isNotBlank()) {
                                        append(" (UID:${socialAccountSettings.pixivUserId})")
                                    }
                                }
                            } else {
                                "未连接（登录后可检测已关注状态并一键关注画师）"
                            }
                            Text(
                                text = pLabel,
                                style = MaterialTheme.typography.bodySmall,
                                color = if (socialAccountSettings.isPixivLinked) {
                                    MaterialTheme.colorScheme.primary
                                } else {
                                    MaterialTheme.colorScheme.onSurfaceVariant
                                },
                            )
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedButton(onClick = { onOpenSocialLogin(SocialPlatform.PIXIV) }) {
                                Text(
                                    text = if (socialAccountSettings.isPixivLinked) "重登" else "网页登录",
                                    maxLines = 1,
                                    softWrap = false,
                                )
                            }
                            if (socialAccountSettings.isPixivLinked) {
                                TextButton(onClick = { onDisconnectSocial(SocialPlatform.PIXIV) }) {
                                    Text("退出", maxLines = 1, softWrap = false)
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedTextField(
                            value = manualPixivCookie,
                            onValueChange = { manualPixivCookie = it },
                            label = { Text("或粘贴 PHPSESSID") },
                            placeholder = { Text("例: 12345678_abcdef...") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        Button(
                            onClick = { onVerifyAndSavePixivCookie(manualPixivCookie) },
                            enabled = manualPixivCookie.trim().isNotEmpty() && !pixivVerifyLoading,
                        ) {
                            if (pixivVerifyLoading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(14.dp),
                                    strokeWidth = 2.dp,
                                    color = MaterialTheme.colorScheme.onPrimary,
                                )
                            } else {
                                Text("验证", maxLines = 1, softWrap = false)
                            }
                        }
                    }

                    if (!pixivVerifyMessage.isNullOrBlank()) {
                        Text(
                            text = pixivVerifyMessage,
                            style = MaterialTheme.typography.bodySmall,
                            color = if (pixivVerifyMessage.startsWith("✅")) {
                                MaterialTheme.colorScheme.primary
                            } else {
                                MaterialTheme.colorScheme.error
                            },
                        )
                    }

                    HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f))

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("X (Twitter) 账号", fontWeight = FontWeight.Medium)
                            val xLabel = if (socialAccountSettings.isXLinked) {
                                "已连接 Web 会话" +
                                    socialAccountSettings.xAccountHandle.takeIf { it.isNotBlank() }?.let { " (@$it)" }.orEmpty()
                            } else {
                                "未连接（登录后可通过应用内 Web 会话检测与关注作者）"
                            }
                            Text(
                                text = xLabel,
                                style = MaterialTheme.typography.bodySmall,
                                color = if (socialAccountSettings.isXLinked) {
                                    MaterialTheme.colorScheme.primary
                                } else {
                                    MaterialTheme.colorScheme.onSurfaceVariant
                                },
                            )
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                            OutlinedButton(onClick = { onOpenSocialLogin(SocialPlatform.X) }) {
                                Text(
                                    text = if (socialAccountSettings.isXLinked) "重登" else "网页登录",
                                    maxLines = 1,
                                    softWrap = false,
                                )
                            }
                            if (socialAccountSettings.isXLinked) {
                                TextButton(onClick = { onDisconnectSocial(SocialPlatform.X) }) {
                                    Text("退出", maxLines = 1, softWrap = false)
                                }
                            }
                        }
                    }

                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text("自动检测识别出的作者是否已关注", style = MaterialTheme.typography.bodyMedium)
                            Text(
                                text = "结果将缓存 5–10 分钟，避免重复请求",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = socialAccountSettings.autoCheckFollowStatus,
                            onCheckedChange = onToggleAutoCheckFollow,
                        )
                    }
                }
            }

            HorizontalDivider()

            Text("远程服务端连接方式", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)

            FlowRow(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                FilterChip(
                    selected = draft.connectionMode == ConnectionMode.SSH_TUNNEL,
                    onClick = { draft = draft.copy(connectionMode = ConnectionMode.SSH_TUNNEL) },
                    label = { Text("内置SSH隧道", maxLines = 1, softWrap = false) },
                )
                FilterChip(
                    selected = draft.connectionMode == ConnectionMode.LOCAL_FORWARDED_PORT,
                    onClick = { draft = draft.copy(connectionMode = ConnectionMode.LOCAL_FORWARDED_PORT) },
                    label = { Text("本地端口", maxLines = 1, softWrap = false) },
                )
                FilterChip(
                    selected = draft.connectionMode == ConnectionMode.DIRECT_HTTP,
                    onClick = { draft = draft.copy(connectionMode = ConnectionMode.DIRECT_HTTP) },
                    label = { Text("HTTP直连", maxLines = 1, softWrap = false) },
                )
            }

            when (draft.connectionMode) {
                ConnectionMode.SSH_TUNNEL -> {
                    Text(
                        text = "模式 A：内置 JSch 按需 SSH 隧道。仅在点击 AI 溯源或应急中转时按需拨号，空闲 3 分钟自动断开，无需开放 8090 公网端口。",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = draft.sshHost,
                            onValueChange = { draft = draft.copy(sshHost = it) },
                            label = { Text("服务器 IP / 域名") },
                            placeholder = { Text("例如 1.2.3.4 或 your.server.com") },
                            singleLine = true,
                            modifier = Modifier.weight(2f),
                        )
                        OutlinedTextField(
                            value = draftPort,
                            onValueChange = { draftPort = it },
                            label = { Text("SSH端口") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        OutlinedTextField(
                            value = draft.sshUsername,
                            onValueChange = { draft = draft.copy(sshUsername = it) },
                            label = { Text("用户名") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                        OutlinedTextField(
                            value = draftRemotePort,
                            onValueChange = { draftRemotePort = it },
                            label = { Text("远端服务端口") },
                            singleLine = true,
                            modifier = Modifier.weight(1f),
                        )
                    }
                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        FilterChip(
                            selected = draft.sshAuthType == SshAuthType.PASSWORD,
                            onClick = { draft = draft.copy(sshAuthType = SshAuthType.PASSWORD) },
                            label = { Text("密码认证") },
                        )
                        FilterChip(
                            selected = draft.sshAuthType == SshAuthType.PRIVATE_KEY,
                            onClick = { draft = draft.copy(sshAuthType = SshAuthType.PRIVATE_KEY) },
                            label = { Text("私钥认证") },
                        )
                    }
                    if (draft.sshAuthType == SshAuthType.PASSWORD) {
                        OutlinedTextField(
                            value = draft.sshPassword,
                            onValueChange = { draft = draft.copy(sshPassword = it) },
                            label = { Text("SSH 密码") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    } else {
                        OutlinedTextField(
                            value = draft.sshPrivateKey,
                            onValueChange = { draft = draft.copy(sshPrivateKey = it) },
                            label = { Text("SSH 私钥内容 (PEM/OpenSSH)") },
                            maxLines = 4,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = draft.sshPassphrase,
                            onValueChange = { draft = draft.copy(sshPassphrase = it) },
                            label = { Text("私钥口令 (如无留空)") },
                            visualTransformation = PasswordVisualTransformation(),
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                    }
                    if (draft.trustedHostKeyBase64.isNotBlank()) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = "已绑定服务器公钥指纹 (${draft.trustedHostKeyBase64.take(16)}...)",
                                style = MaterialTheme.typography.bodySmall,
                            )
                            TextButton(onClick = { draft = draft.copy(trustedHostKeyBase64 = "") }) {
                                Text("重置指纹")
                            }
                        }
                    }
                }

                ConnectionMode.LOCAL_FORWARDED_PORT -> {
                    OutlinedTextField(
                        value = draft.localForwardedUrl,
                        onValueChange = { draft = draft.copy(localForwardedUrl = it) },
                        label = { Text("本地已转发服务地址（如通过 SSH 工具转发的本地端口）") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }

                ConnectionMode.DIRECT_HTTP -> {
                    OutlinedTextField(
                        value = draft.directHttpUrl,
                        onValueChange = { draft = draft.copy(directHttpUrl = it) },
                        label = { Text("服务器公网 HTTP/HTTPS 地址") },
                        placeholder = { Text("例如 http://your-server:8090") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }

            OutlinedTextField(
                value = draft.apiToken,
                onValueChange = { draft = draft.copy(apiToken = it) },
                label = { Text("TRACER_API_TOKEN（部署脚本生成）") },
                visualTransformation = PasswordVisualTransformation(),
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )

            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(IntrinsicSize.Min),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedButton(
                    onClick = {
                        val updated = buildCurrentDraft()
                        onSaveServerSettings(updated)
                        onTestConnection(updated)
                    },
                    enabled = !healthCheckLoading,
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .heightIn(min = 44.dp),
                ) {
                    if (healthCheckLoading) {
                        CircularProgressIndicator(modifier = Modifier.size(16.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(6.dp))
                        Text("测试中...", maxLines = 1, softWrap = false)
                    } else {
                        Text("保存并测试", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                    }
                }
                Button(
                    onClick = {
                        onSaveServerSettings(buildCurrentDraft())
                        onDismiss()
                    },
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .heightIn(min = 44.dp),
                ) {
                    Text("保存设置", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                }
            }

            if (!healthCheckMessage.isNullOrBlank()) {
                Text(
                    text = healthCheckMessage,
                    style = MaterialTheme.typography.bodySmall,
                    color = if (healthCheckMessage.startsWith("✅")) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.error
                    },
                )
            }

            Spacer(modifier = Modifier.height(8.dp))
        }
    }
}
