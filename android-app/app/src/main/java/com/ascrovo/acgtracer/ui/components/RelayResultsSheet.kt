package com.ascrovo.acgtracer.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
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
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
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
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import coil3.compose.AsyncImage
import com.ascrovo.acgtracer.data.TraceHistoryLogic
import com.ascrovo.acgtracer.network.OriginalImageDownloader
import com.ascrovo.acgtracer.network.ProxyRelayResponse
import com.ascrovo.acgtracer.util.WebResultExtractor

@Composable
fun RelayResultsSheet(
    loading: Boolean,
    response: ProxyRelayResponse?,
    error: String?,
    sessionTrafficBytes: Long,
    onDismiss: () -> Unit,
    onRunRelaySearch: () -> Unit,
    onDisableRelay: () -> Unit,
    onOpenUrl: ((String) -> Unit)? = null,
    onCopyText: ((label: String, value: String) -> Unit)? = null,
    onDownloadOriginal: ((sourceUrl: String, artist: String) -> Unit)? = null,
    onFavoriteArtist: ((artist: String, platform: String, url: String) -> Unit)? = null,
    favoriteArtistKeys: Set<String> = emptySet(),
) {
    val context = LocalContext.current
    val launchUrl: (String) -> Unit = { url ->
        if (onOpenUrl != null) onOpenUrl(url) else openExternalUrl(context, url)
    }
    val copyField: (String, String) -> Unit = { label, value ->
        if (onCopyText != null) {
            onCopyText(label, value)
        } else {
            val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            cm?.setPrimaryClip(ClipData.newPlainText(label, value))
            Toast.makeText(context, "已复制$label", Toast.LENGTH_SHORT).show()
        }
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
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column {
                    Text(
                        text = "应急服务器中转识图结果",
                        style = MaterialTheme.typography.titleLarge,
                        fontWeight = FontWeight.Bold,
                    )
                    Text(
                        text = "经远程服务端代理查询 · 本次总耗流 ${formatTrafficSize(sessionTrafficBytes)}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                Button(
                    onClick = onRunRelaySearch,
                    enabled = !loading,
                    modifier = Modifier.weight(1f),
                ) {
                    if (loading) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(16.dp),
                            strokeWidth = 2.dp,
                            color = MaterialTheme.colorScheme.onPrimary,
                        )
                        Spacer(Modifier.width(8.dp))
                        Text("正在中转查询...")
                    } else {
                        Text("立即中转查 SauceNAO / Trace.moe / Iqdb")
                    }
                }
            }

            if (!error.isNullOrBlank()) {
                Text(text = "错误：$error", color = MaterialTheme.colorScheme.error)
            }

            response?.results?.forEach { engineResult ->
                Card(
                    colors = CardDefaults.cardColors(
                        containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                    ),
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text(
                            text = "${engineResult.engine} (${if (engineResult.ok) "${engineResult.items.size} 条候选" else "未返回结果"})",
                            style = MaterialTheme.typography.titleMedium,
                            fontWeight = FontWeight.SemiBold,
                        )
                        if (!engineResult.ok && engineResult.error.isNotBlank()) {
                            Text(
                                text = "⚠️ ${engineResult.error}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.error,
                                fontWeight = FontWeight.Medium,
                            )
                        }
                        engineResult.items.forEach { item ->
                            val targetUrl = item.urls.firstOrNull().orEmpty().ifBlank { item.sourceUrl }
                            val parsedTarget = WebResultExtractor.parseSourceLink(targetUrl)
                            val extractedAuthorId = item.urls.firstNotNullOfOrNull { u ->
                                WebResultExtractor.extractAuthorIdFromUrl(u).takeIf { it.isNotBlank() }
                            }.orEmpty().ifBlank { parsedTarget?.authorIdHint.orEmpty() }
                            Surface(
                                shape = RoundedCornerShape(8.dp),
                                color = MaterialTheme.colorScheme.surface,
                                modifier = Modifier
                                    .fillMaxWidth()
                                    .clickable(enabled = targetUrl.isNotBlank()) {
                                        launchUrl(targetUrl)
                                    },
                            ) {
                                Row(
                                    modifier = Modifier.padding(8.dp),
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                                ) {
                                    val thumb = item.thumbnail.ifBlank { item.previewUrl }
                                    if (thumb.isNotBlank()) {
                                        AsyncImage(
                                            model = thumb,
                                            contentDescription = null,
                                            contentScale = ContentScale.Crop,
                                            modifier = Modifier.size(56.dp).clip(RoundedCornerShape(6.dp)),
                                        )
                                    }
                                    Column(modifier = Modifier.weight(1f)) {
                                        Text(
                                            text = item.title.ifBlank { "匹配条目" },
                                            style = MaterialTheme.typography.labelLarge,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                        )
                                        val simLabel = when {
                                            item.similarity != null -> "相似度 ${item.similarity}%"
                                            item.similarityText.isNotBlank() -> item.similarityText
                                            else -> ""
                                        }
                                        val meta = listOfNotNull(
                                            simLabel.takeIf { it.isNotBlank() },
                                            item.author.takeIf { it.isNotBlank() }?.let { "画师: $it" },
                                        ).joinToString(" · ")
                                        if (meta.isNotBlank()) {
                                            Text(text = meta, style = MaterialTheme.typography.bodySmall)
                                        }
                                        if (targetUrl.isNotBlank()) {
                                            Text(
                                                text = targetUrl,
                                                style = MaterialTheme.typography.bodySmall,
                                                color = MaterialTheme.colorScheme.primary,
                                                maxLines = 1,
                                                overflow = TextOverflow.Ellipsis,
                                            )
                                        }
                                        CopyableIdChipsRow(
                                            pid = parsedTarget?.pid.orEmpty(),
                                            authorId = extractedAuthorId,
                                            username = item.author,
                                            onCopy = copyField,
                                            compact = true,
                                        )
                                        val supportsHd = targetUrl.isNotBlank() &&
                                            OriginalImageDownloader.parseHdTargetUrl(targetUrl) != null &&
                                            onDownloadOriginal != null
                                        val canFav = item.author.isNotBlank() && onFavoriteArtist != null
                                        if (supportsHd || canFav) {
                                            Row(
                                                horizontalArrangement = Arrangement.spacedBy(8.dp),
                                                verticalAlignment = Alignment.CenterVertically,
                                            ) {
                                                if (supportsHd && onDownloadOriginal != null) {
                                                    TextButton(
                                                        onClick = { onDownloadOriginal(targetUrl, item.author) },
                                                    ) {
                                                        Text("下载原图", maxLines = 1, softWrap = false)
                                                    }
                                                }
                                                if (canFav && onFavoriteArtist != null) {
                                                    val isFav = TraceHistoryLogic.normalizeArtistKey(item.author) in
                                                        favoriteArtistKeys
                                                    TextButton(
                                                        onClick = {
                                                            onFavoriteArtist(
                                                                item.author,
                                                                engineResult.engine,
                                                                targetUrl,
                                                            )
                                                        },
                                                    ) {
                                                        Text(
                                                            text = if (isFav) "已藏画师" else "收藏画师",
                                                            maxLines = 1,
                                                            softWrap = false,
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
            }

            Spacer(modifier = Modifier.height(4.dp))
            Button(
                onClick = {
                    onDisableRelay()
                    onDismiss()
                },
                modifier = Modifier.fillMaxWidth(),
            ) {
                Text("查完了，立即关闭服务器流量中转")
            }
        }
    }
}
