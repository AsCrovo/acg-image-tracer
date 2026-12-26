package com.ascrovo.acgtracer.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.widget.Toast
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AssistChip
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import com.ascrovo.acgtracer.data.ConnectionMode
import com.ascrovo.acgtracer.network.Stage1Result
import com.ascrovo.acgtracer.network.Stage2Result
import com.ascrovo.acgtracer.network.TunnelState
import com.ascrovo.acgtracer.network.TunnelStatus
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import kotlin.math.roundToInt

@Composable
fun AiAssistBottomSheet(
    connectionMode: ConnectionMode,
    tunnelStatus: TunnelStatus,
    aiTrafficBytes: Long,
    stage1Loading: Boolean,
    stage1Result: Stage1Result?,
    stage1Error: String?,
    stage2Loading: Boolean,
    stage2Result: Stage2Result?,
    stage2Error: String?,
    onDismiss: () -> Unit,
    onRunStage1: (forceRefresh: Boolean) -> Unit,
    onRunStage2: (forceRefresh: Boolean) -> Unit,
    onSearchKeywordInWebView: (query: String) -> Unit,
    onOpenSettings: () -> Unit,
    onOpenUrl: ((String) -> Unit)? = null,
) {
    val context = LocalContext.current
    val launchUrl: (String) -> Unit = { url ->
        if (onOpenUrl != null) onOpenUrl(url) else openExternalUrl(context, url)
    }
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)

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
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column {
                    Text(
                        text = "✨ AI 分级辅助溯源",
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Bold,
                    )
                    val modeText = when (connectionMode) {
                        ConnectionMode.SSH_TUNNEL -> when (tunnelStatus.state) {
                            TunnelState.CONNECTED -> "SSH隧道已连通 (${tunnelStatus.localEndpoint})"
                            TunnelState.CONNECTING -> "正在拨号 SSH 隧道..."
                            TunnelState.ERROR -> "SSH隧道异常"
                            TunnelState.IDLE -> "SSH按需隧道 (未触发时0连接)"
                        }
                        ConnectionMode.LOCAL_FORWARDED_PORT -> "本地端口转发模式"
                        ConnectionMode.DIRECT_HTTP -> "HTTP Token 直连模式"
                    }
                    Text(
                        text = "$modeText · 本次AI耗流 ${formatTrafficSize(aiTrafficBytes)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                TextButton(onClick = onOpenSettings) {
                    Text("连接设置")
                }
            }

            // Stage 1: AI Fast Triage
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.SpaceBetween,
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "第 1 步：AI 快筛 + 图站反查",
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold,
                            )
                            Text(
                                text = "Flash 识别角色/画师签名 OCR，并自动经服务器查 Danbooru/Trace.moe",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { onRunStage1(false) },
                            enabled = !stage1Loading,
                            modifier = Modifier.weight(1f),
                        ) {
                            if (stage1Loading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(16.dp),
                                    strokeWidth = 2.dp,
                                    color = MaterialTheme.colorScheme.onPrimary,
                                )
                                Spacer(Modifier.width(8.dp))
                                Text("快筛中...", maxLines = 1, softWrap = false)
                            } else {
                                Text(
                                    text = if (stage1Result == null) "⚡ 开始 AI 快筛" else "重新快筛",
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                        if (stage1Result != null && !stage1Loading) {
                            OutlinedButton(onClick = { onRunStage1(true) }) {
                                Text("强制刷新", maxLines = 1, softWrap = false)
                            }
                        }
                    }

                    if (!stage1Error.isNullOrBlank()) {
                        Text(
                            text = "错误：$stage1Error",
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }

                    if (stage1Result != null) {
                        HorizontalDivider()
                        Stage1ResultContent(
                            result = stage1Result,
                            onCopy = { txt -> copyText(context, txt) },
                            onSearchKeyword = onSearchKeywordInWebView,
                            onOpenUrl = launchUrl,
                        )
                    }
                }
            }

            // Stage 2: Pro Grounded Deep Search
            Card(
                colors = CardDefaults.cardColors(
                    containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                ),
            ) {
                Column(
                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        text = "第 2 步：Pro 联网深度溯源（手动触发）",
                        style = MaterialTheme.typography.titleMedium,
                        fontWeight = FontWeight.SemiBold,
                    )
                    Text(
                        text = "快筛未能锁定时再启用：由 Gemini Pro + Google Search 联网深挖 Pixiv/X/B站原帖",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )

                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                        Button(
                            onClick = { onRunStage2(false) },
                            enabled = !stage2Loading,
                            modifier = Modifier.weight(1f),
                        ) {
                            if (stage2Loading) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(16.dp),
                                    strokeWidth = 2.dp,
                                    color = MaterialTheme.colorScheme.onPrimary,
                                )
                                Spacer(Modifier.width(8.dp))
                                Text("Pro 联网检索中...", maxLines = 1, softWrap = false)
                            } else {
                                Text(
                                    text = "🌐 启动 Pro 联网深搜",
                                    maxLines = 1,
                                    softWrap = false,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                        }
                        if (stage2Result != null && !stage2Loading) {
                            OutlinedButton(onClick = { onRunStage2(true) }) {
                                Text("强制重搜", maxLines = 1, softWrap = false)
                            }
                        }
                    }

                    if (!stage2Error.isNullOrBlank()) {
                        Text(
                            text = "错误：$stage2Error",
                            color = MaterialTheme.colorScheme.error,
                            style = MaterialTheme.typography.bodySmall,
                        )
                    }

                    if (stage2Result != null) {
                        HorizontalDivider()
                        if (stage2Result.cached) {
                            Text(
                                text = "✅ 命中服务器缓存（0 额度消耗）",
                                style = MaterialTheme.typography.labelMedium,
                                color = MaterialTheme.colorScheme.primary,
                            )
                        }
                        val codeBg = MaterialTheme.colorScheme.surfaceContainerHighest
                        Text(
                            text = formatSimpleMarkdown(stage2Result.analysisMarkdown, codeBg),
                            style = MaterialTheme.typography.bodyMedium,
                        )
                        if (stage2Result.verifiedSources.isNotEmpty()) {
                            Text(
                                text = "联网检索到的相关网页（点击验证）：",
                                style = MaterialTheme.typography.labelLarge,
                                fontWeight = FontWeight.SemiBold,
                            )
                            stage2Result.verifiedSources.forEach { link ->
                                Surface(
                                    modifier = Modifier
                                        .fillMaxWidth()
                                        .clickable { launchUrl(link.url) },
                                    shape = RoundedCornerShape(8.dp),
                                    color = MaterialTheme.colorScheme.secondaryContainer,
                                ) {
                                    Column(modifier = Modifier.padding(10.dp)) {
                                        Text(
                                            text = link.title.ifBlank { link.url },
                                            style = MaterialTheme.typography.labelLarge,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                        Text(
                                            text = link.url,
                                            style = MaterialTheme.typography.bodySmall,
                                            color = MaterialTheme.colorScheme.primary,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun Stage1ResultContent(
    result: Stage1Result,
    onCopy: (String) -> Unit,
    onSearchKeyword: (String) -> Unit,
    onOpenUrl: (String) -> Unit,
) {
    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            if (result.cached) {
                Surface(
                    shape = RoundedCornerShape(6.dp),
                    color = MaterialTheme.colorScheme.primaryContainer,
                ) {
                    Text(
                        text = "⚡ 命中缓存(${result.cacheMatchType})",
                        style = MaterialTheme.typography.labelSmall,
                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                    )
                }
            }
            Surface(
                shape = RoundedCornerShape(6.dp),
                color = MaterialTheme.colorScheme.tertiaryContainer,
            ) {
                Text(
                    text = "类型: ${result.mediaType}",
                    style = MaterialTheme.typography.labelSmall,
                    modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                )
            }
        }

        if (result.summary.isNotBlank()) {
            Text(text = result.summary, style = MaterialTheme.typography.bodyMedium)
        }
        if (result.aiProbabilityNote.isNotBlank()) {
            Text(
                text = "画风/AI判别：${result.aiProbabilityNote}",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }

        if (result.characters.isNotEmpty()) {
            Text("识别角色与作品：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            result.characters.forEach { ch ->
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = MaterialTheme.colorScheme.surface,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Column(modifier = Modifier.padding(10.dp), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        val conf = (ch.confidence * 100).roundToInt()
                        Text(
                            text = "${ch.nameZh} ${if (ch.nameJa.isNotBlank()) "(${ch.nameJa})" else ""} · ${ch.workTitle} [$conf%]",
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (ch.visualEvidence.isNotBlank()) {
                            Text(text = ch.visualEvidence, style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }

        val ocr = result.ocrClues
        val hasOcr = ocr.artistSignatures.isNotEmpty() || ocr.watermarks.isNotEmpty() || ocr.dialogueText.isNotBlank()
        if (hasOcr) {
            Text("画面文字 / 画师签名 OCR：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            if (ocr.artistSignatures.isNotEmpty()) {
                Text("签名/ID: ${ocr.artistSignatures.joinToString(" , ")}", style = MaterialTheme.typography.bodySmall)
            }
            if (ocr.watermarks.isNotEmpty()) {
                Text("水印: ${ocr.watermarks.joinToString(" , ")}", style = MaterialTheme.typography.bodySmall)
            }
            if (ocr.dialogueText.isNotBlank()) {
                Text("台词/文字: ${ocr.dialogueText}", style = MaterialTheme.typography.bodySmall)
            }
        }

        if (result.danbooruTags.isNotEmpty()) {
            Text("Danbooru 特征 Tags（点击复制）：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                result.danbooruTags.forEach { tag ->
                    AssistChip(
                        onClick = { onCopy(tag) },
                        label = { Text(tag) },
                    )
                }
            }
        }

        if (result.suggestedQueries.isNotEmpty()) {
            Text("一键在内置浏览器搜词：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                result.suggestedQueries.forEach { q ->
                    AssistChip(
                        onClick = { onSearchKeyword(q) },
                        label = { Text("🔍 $q") },
                    )
                }
            }
        }

        if (result.booruMatches.isNotEmpty()) {
            Text("图站 API 自动反查候选（点击打开）：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            result.booruMatches.forEach { item ->
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = MaterialTheme.colorScheme.secondaryContainer,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            onOpenUrl(item.sourceUrl.ifBlank { item.postUrl })
                        },
                ) {
                    Row(
                        modifier = Modifier.padding(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        if (item.previewUrl.isNotBlank()) {
                            AsyncImage(
                                model = item.previewUrl,
                                contentDescription = null,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.size(54.dp).clip(RoundedCornerShape(6.dp)),
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Text(
                                text = "${item.engine} · 画师: ${item.artist.ifBlank { "未知" }}",
                                style = MaterialTheme.typography.labelLarge,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                            if (item.character.isNotBlank()) {
                                Text(
                                    text = "角色: ${item.character}",
                                    style = MaterialTheme.typography.bodySmall,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                )
                            }
                            Text(
                                text = item.sourceUrl.ifBlank { item.postUrl },
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.primary,
                                maxLines = 1,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
        }

        if (result.animeMatches.isNotEmpty()) {
            Text("番剧截图 Trace.moe 命中：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            result.animeMatches.forEach { am ->
                Surface(
                    shape = RoundedCornerShape(8.dp),
                    color = MaterialTheme.colorScheme.secondaryContainer,
                    modifier = Modifier
                        .fillMaxWidth()
                        .clickable {
                            if (am.sourceUrl.isNotBlank()) onOpenUrl(am.sourceUrl)
                        },
                ) {
                    Row(
                        modifier = Modifier.padding(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        if (am.previewUrl.isNotBlank()) {
                            AsyncImage(
                                model = am.previewUrl,
                                contentDescription = null,
                                contentScale = ContentScale.Crop,
                                modifier = Modifier.size(64.dp, 46.dp).clip(RoundedCornerShape(6.dp)),
                            )
                        }
                        Column(modifier = Modifier.weight(1f)) {
                            Text(am.title, style = MaterialTheme.typography.labelLarge)
                            Text("相似度: ${am.similarity}%", style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
            }
        }

        if (result.verificationLinks.isNotEmpty()) {
            Text("核验直达链接：", style = MaterialTheme.typography.labelLarge, fontWeight = FontWeight.SemiBold)
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                result.verificationLinks.forEach { lk ->
                    OutlinedButton(onClick = { onOpenUrl(lk.url) }) {
                        Text(lk.label, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
        }
    }
}

private fun copyText(context: Context, text: String) {
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
    cm.setPrimaryClip(ClipData.newPlainText("tag", text))
    Toast.makeText(context, "已复制: $text", Toast.LENGTH_SHORT).show()
}

private fun formatSimpleMarkdown(
    markdown: String,
    codeBg: androidx.compose.ui.graphics.Color,
): AnnotatedString = buildAnnotatedString {
    val lines = markdown.replace("\r\n", "\n").split('\n')
    val inlineTokenRe = Regex("""\*\*(.+?)\*\*|`([^`]+)`""")
    lines.forEachIndexed { idx, rawLine ->
        val trimmed = rawLine.trimStart()
        val headingMatch = Regex("""^(#{1,4})\s+(.+)$""").find(trimmed)
        if (headingMatch != null) {
            withStyle(SpanStyle(fontWeight = FontWeight.Bold)) {
                append(headingMatch.groupValues[2])
            }
        } else {
            val content = when {
                trimmed.startsWith("- ") || trimmed.startsWith("* ") -> "• " + trimmed.drop(2)
                else -> rawLine
            }
            var cursor = 0
            for (m in inlineTokenRe.findAll(content)) {
                if (m.range.first > cursor) {
                    append(content.substring(cursor, m.range.first))
                }
                val bold = m.groupValues[1]
                val code = m.groupValues[2]
                if (bold.isNotEmpty()) {
                    withStyle(SpanStyle(fontWeight = FontWeight.Bold)) {
                        append(bold)
                    }
                } else {
                    withStyle(SpanStyle(fontFamily = FontFamily.Monospace, background = codeBg)) {
                        append(code)
                    }
                }
                cursor = m.range.last + 1
            }
            if (cursor < content.length) {
                append(content.substring(cursor))
            }
        }
        if (idx < lines.lastIndex) append('\n')
    }
}

fun openExternalUrl(
    context: Context,
    url: String,
    preferNativeApp: Boolean = true,
    preferredPixivPackage: String = "",
) {
    ExternalAppLauncher.openUrl(
        context = context,
        rawUrl = url,
        preferNativeApp = preferNativeApp,
        preferredPixivPackage = preferredPixivPackage,
    )
}

fun formatTrafficSize(bytes: Long): String {
    if (bytes <= 0L) return "0 KB"
    val kb = bytes / 1024.0
    return if (kb >= 1024.0) {
        String.format("%.2f MB", kb / 1024.0)
    } else {
        String.format("%.1f KB", kb)
    }
}
