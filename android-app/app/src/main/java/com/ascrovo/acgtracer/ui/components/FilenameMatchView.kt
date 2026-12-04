package com.ascrovo.acgtracer.ui.components

import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.widget.Toast
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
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
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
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
import com.ascrovo.acgtracer.network.OriginalImageDownloader
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import com.ascrovo.acgtracer.util.FilenameClue
import com.ascrovo.acgtracer.util.FollowTarget
import com.ascrovo.acgtracer.util.FollowUiState
import com.ascrovo.acgtracer.util.PreparedSearchImage
import com.ascrovo.acgtracer.util.SocialPlatform

@Composable
fun FilenameMatchPrimaryView(
    image: PreparedSearchImage,
    clue: FilenameClue,
    isEnriching: Boolean,
    enabledSiteCount: Int,
    onContinueWebSearch: () -> Unit,
    onOpenCrop: () -> Unit,
    onOpenUrl: ((String) -> Unit)? = null,
    onCopyText: ((label: String, value: String) -> Unit)? = null,
    onDownloadOriginal: ((sourceUrl: String, artist: String) -> Unit)? = null,
    onFavoriteArtist: ((artist: String, platform: String, url: String) -> Unit)? = null,
    isArtistFavorited: Boolean = false,
    followTarget: FollowTarget? = null,
    followState: FollowUiState = FollowUiState(),
    onFollowAction: ((FollowTarget) -> Unit)? = null,
    onUnfollowRequest: ((FollowTarget) -> Unit)? = null,
    onOpenSocialLogin: ((SocialPlatform) -> Unit)? = null,
    onRetryOrWebFollow: ((FollowTarget) -> Unit)? = null,
) {
    val context = LocalContext.current
    val launchUrl: (String) -> Unit = { target ->
        if (onOpenUrl != null) onOpenUrl(target) else openExternalUrl(context, target)
    }
    val copyField: (String, String) -> Unit = { label, value ->
        if (onCopyText != null) onCopyText(label, value) else copyTextToClipboard(context, label, value)
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(rememberScrollState())
            .padding(horizontal = 16.dp, vertical = 14.dp)
            .padding(bottom = 76.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // 1. Highlight Banner Card
        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(
                containerColor = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.72f),
            ),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    Icon(
                        imageVector = TracerIcons.Bolt,
                        contentDescription = null,
                        tint = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.size(22.dp),
                    )
                    Text(
                        text = "文件名极速命中 · 已暂停网页搜图省电省流",
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.Bold,
                        modifier = Modifier.weight(1f),
                    )
                    Surface(
                        shape = RoundedCornerShape(50),
                        color = MaterialTheme.colorScheme.primary,
                    ) {
                        Text(
                            text = clue.platform.ifBlank { "已识别" },
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onPrimary,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 1,
                            softWrap = false,
                            modifier = Modifier.padding(horizontal = 10.dp, vertical = 4.dp),
                        )
                    }
                }

                if (clue.note.isNotBlank()) {
                    Text(
                        text = clue.note,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onPrimaryContainer,
                    )
                }

                if (isEnriching) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        CircularProgressIndicator(modifier = Modifier.size(14.dp), strokeWidth = 2.dp)
                        Text(
                            text = "正在联网补全画师 / 作品 / 角色元数据...",
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.primary,
                        )
                    }
                }
            }
        }

        // 2. Preview + Parsed Metadata Card
        Card(
            shape = RoundedCornerShape(20.dp),
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surface),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Column(
                modifier = Modifier.fillMaxWidth().padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(12.dp),
                ) {
                    AsyncImage(
                        model = image.webSearchFile,
                        contentDescription = "待查图片缩略图",
                        contentScale = ContentScale.Crop,
                        modifier = Modifier
                            .size(84.dp)
                            .clip(RoundedCornerShape(12.dp))
                            .clickable(onClick = onOpenCrop),
                    )
                    Column(
                        modifier = Modifier.weight(1f),
                        verticalArrangement = Arrangement.spacedBy(4.dp),
                    ) {
                        Text(
                            text = image.displayName,
                            style = MaterialTheme.typography.titleSmall,
                            fontWeight = FontWeight.SemiBold,
                            maxLines = 2,
                            overflow = TextOverflow.Ellipsis,
                        )
                        Text(
                            text = "${image.width} × ${image.height} · 点击缩略图可裁剪重搜",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f))

                val platformDisplay = if (clue.originalPlatform.isNotBlank() &&
                    !clue.originalPlatform.equals(clue.platform, ignoreCase = true)
                ) {
                    "${clue.platform} → ${clue.originalPlatform}"
                } else {
                    clue.platform
                }
                CopyableInfoRow("来源平台", platformDisplay)
                val pidDisplay = buildString {
                    if (clue.pid.isNotBlank()) {
                        append(clue.pid)
                        if (clue.pageIndex != null) append(" (p${clue.pageIndex})")
                    }
                }
                CopyableInfoRow("作品 PID", pidDisplay, copyLabel = "PID", copyValue = clue.pid, onCopy = copyField)
                CopyableInfoRow("作者 ID", clue.authorId, copyLabel = "作者ID", copyValue = clue.authorId, onCopy = copyField)
                CopyableInfoRow("用户名/画师", clue.artist, copyLabel = "用户名", copyValue = clue.artist, onCopy = copyField)
                CopyableInfoRow("标题", clue.title)
                CopyableInfoRow("所属作品", clue.work)
                CopyableInfoRow("角色", clue.character)
                CopyableInfoRow(
                    label = if (clue.originalSourceUrl.isNotBlank()) "原始出处" else "原帖地址",
                    value = clue.primaryUrl,
                    copyLabel = "出处链接",
                    copyValue = clue.primaryUrl,
                    onCopy = copyField,
                )
                CopyableInfoRow(
                    label = "Danbooru",
                    value = clue.booruPostUrl,
                    copyLabel = "图站链接",
                    copyValue = clue.booruPostUrl,
                    onCopy = copyField,
                )

                CopyableIdChipsRow(
                    pid = clue.pid,
                    authorId = clue.authorId,
                    username = clue.artist,
                    onCopy = copyField,
                )

                if (followTarget != null && onFollowAction != null) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween,
                    ) {
                        Text(
                            text = "账号联动关注",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        AuthorFollowActionPill(
                            target = followTarget,
                            state = followState,
                            onClickFollow = { onFollowAction(followTarget) },
                            onClickUnfollow = { onUnfollowRequest?.invoke(followTarget) },
                            onClickConnectAccount = { onOpenSocialLogin?.invoke(followTarget.platform) },
                            onClickRetryOrWeb = { onRetryOrWebFollow?.invoke(followTarget) },
                        )
                    }
                }

                if (clue.tags.isNotEmpty()) {
                    FlowRow(
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                        verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        clue.tags.take(12).forEach { tag ->
                            Surface(
                                shape = RoundedCornerShape(50),
                                color = MaterialTheme.colorScheme.surfaceContainerLow,
                                border = BorderStroke(
                                    1.dp,
                                    MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.6f),
                                ),
                            ) {
                                Text(
                                    text = tag,
                                    style = MaterialTheme.typography.labelSmall,
                                    maxLines = 1,
                                    overflow = TextOverflow.Ellipsis,
                                    modifier = Modifier.padding(horizontal = 9.dp, vertical = 4.dp),
                                )
                            }
                        }
                    }
                }
            }
        }

        // 3. Direct Open & Copy Actions
        if (clue.primaryUrl.isNotBlank()) {
            Button(
                onClick = { launchUrl(clue.primaryUrl) },
                shape = RoundedCornerShape(14.dp),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 48.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.OpenInNew,
                    contentDescription = null,
                    modifier = Modifier.size(18.dp),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = ExternalAppLauncher.openButtonLabelForUrl(clue.primaryUrl),
                    maxLines = 1,
                    softWrap = false,
                    overflow = TextOverflow.Ellipsis,
                    fontWeight = FontWeight.SemiBold,
                )
            }
        }

        val secondaryUrl = clue.booruPostUrl
        if (secondaryUrl.isNotBlank()) {
            OutlinedButton(
                onClick = { launchUrl(secondaryUrl) },
                shape = RoundedCornerShape(14.dp),
                contentPadding = PaddingValues(horizontal = 16.dp, vertical = 10.dp),
                modifier = Modifier
                    .fillMaxWidth()
                    .heightIn(min = 46.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.OpenInNew,
                    contentDescription = null,
                    modifier = Modifier.size(17.dp),
                )
                Spacer(Modifier.width(8.dp))
                Text(
                    text = "打开图站页面 (${clue.platform.ifBlank { "Danbooru" }})",
                    maxLines = 1,
                    softWrap = false,
                    overflow = TextOverflow.Ellipsis,
                )
            }
        }

        if (clue.primaryUrl.isNotBlank()) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(IntrinsicSize.Min),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                OutlinedButton(
                    onClick = { copyField("出处链接", clue.primaryUrl) },
                    shape = RoundedCornerShape(14.dp),
                    contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxHeight()
                        .heightIn(min = 46.dp),
                ) {
                    Icon(
                        imageVector = TracerIcons.Copy,
                        contentDescription = null,
                        modifier = Modifier.size(16.dp),
                    )
                    Spacer(Modifier.width(6.dp))
                    Text(
                        text = if (clue.originalSourceUrl.isNotBlank()) "复制原始链接" else "复制链接",
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                    )
                }

                if (secondaryUrl.isNotBlank()) {
                    OutlinedButton(
                        onClick = { copyField("图站链接", secondaryUrl) },
                        shape = RoundedCornerShape(14.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight()
                            .heightIn(min = 46.dp),
                    ) {
                        Icon(
                            imageVector = TracerIcons.Copy,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "复制图站链接",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }

        val hdUrl = listOf(clue.primaryUrl, clue.sourceUrl, clue.postUrl)
            .firstOrNull { it.isNotBlank() && OriginalImageDownloader.parseHdTargetUrl(it) != null }
            .orEmpty()
        val supportsHd = hdUrl.isNotBlank() && OriginalImageDownloader.parseHdTargetUrl(hdUrl) != null
        val canFavArtist = clue.artist.isNotBlank() && onFavoriteArtist != null
        if ((supportsHd && onDownloadOriginal != null) || canFavArtist) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(IntrinsicSize.Min),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                if (supportsHd && onDownloadOriginal != null) {
                    FilledTonalButton(
                        onClick = { onDownloadOriginal(hdUrl, clue.artist) },
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight(),
                    ) {
                        Icon(
                            imageVector = TracerIcons.Download,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = "下载高清原图",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
                if (canFavArtist) {
                    OutlinedButton(
                        onClick = {
                            onFavoriteArtist?.invoke(
                                clue.artist,
                                clue.platform,
                                clue.primaryUrl,
                            )
                        },
                        shape = RoundedCornerShape(12.dp),
                        contentPadding = PaddingValues(horizontal = 10.dp, vertical = 10.dp),
                        modifier = Modifier
                            .weight(1f)
                            .fillMaxHeight(),
                    ) {
                        Icon(
                            imageVector = if (isArtistFavorited) TracerIcons.Star else TracerIcons.StarOutline,
                            contentDescription = null,
                            modifier = Modifier.size(16.dp),
                        )
                        Spacer(Modifier.width(6.dp))
                        Text(
                            text = if (isArtistFavorited) "已藏画师" else "收藏画师",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }
            }
        }

        // 4. Fallback to Full Parallel WebView Search
        FilledTonalButton(
            onClick = onContinueWebSearch,
            shape = RoundedCornerShape(14.dp),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 12.dp),
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 48.dp),
        ) {
            Icon(
                imageVector = TracerIcons.Search,
                contentDescription = null,
                modifier = Modifier.size(18.dp),
            )
            Spacer(Modifier.width(8.dp))
            Text(
                text = "仍要启动 ${enabledSiteCount} 路全网搜图",
                maxLines = 1,
                softWrap = false,
                overflow = TextOverflow.Ellipsis,
            )
        }
    }
}

@Composable
fun FilenameMatchCompactBanner(
    clue: FilenameClue,
    isEnriching: Boolean,
    canReturnToMatchCard: Boolean,
    onReturnToMatchCard: () -> Unit,
    onOpenUrl: ((String) -> Unit)? = null,
    onCopyText: ((label: String, value: String) -> Unit)? = null,
    followTarget: FollowTarget? = null,
    followState: FollowUiState = FollowUiState(),
    onFollowAction: ((FollowTarget) -> Unit)? = null,
    onUnfollowRequest: ((FollowTarget) -> Unit)? = null,
    onOpenSocialLogin: ((SocialPlatform) -> Unit)? = null,
    onRetryOrWebFollow: ((FollowTarget) -> Unit)? = null,
) {
    val context = LocalContext.current
    val launchUrl: (String) -> Unit = { target ->
        if (onOpenUrl != null) onOpenUrl(target) else openExternalUrl(context, target)
    }
    val copyField: (String, String) -> Unit = { label, value ->
        if (onCopyText != null) onCopyText(label, value) else copyTextToClipboard(context, label, value)
    }
    val platformText = if (clue.originalPlatform.isNotBlank() &&
        !clue.originalPlatform.equals(clue.platform, ignoreCase = true)
    ) {
        "${clue.platform}→${clue.originalPlatform}"
    } else {
        clue.platform
    }
    val headline = buildString {
        append("文件名命中 $platformText")
        if (clue.pid.isNotBlank()) append(" #${clue.pid}")
        if (clue.artist.isNotBlank()) append(" · ${clue.artist}")
    }
    val subline = clue.title.ifBlank { clue.work.ifBlank { clue.note } }

    Surface(
        color = MaterialTheme.colorScheme.primaryContainer.copy(alpha = 0.78f),
        tonalElevation = 2.dp,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 10.dp, vertical = 6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Icon(
                    imageVector = TracerIcons.Bolt,
                    contentDescription = null,
                    tint = MaterialTheme.colorScheme.primary,
                    modifier = Modifier.size(16.dp),
                )
                Column(modifier = Modifier.weight(1f)) {
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        Text(
                            text = headline,
                            style = MaterialTheme.typography.labelMedium,
                            fontWeight = FontWeight.Bold,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false),
                        )
                        if (isEnriching) {
                            CircularProgressIndicator(modifier = Modifier.size(12.dp), strokeWidth = 1.8.dp)
                        }
                    }
                    if (subline.isNotBlank()) {
                        Text(
                            text = subline,
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onPrimaryContainer,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }

                if (canReturnToMatchCard) {
                    TextButton(
                        onClick = onReturnToMatchCard,
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                    ) {
                        Text("详情", maxLines = 1, softWrap = false, style = MaterialTheme.typography.labelMedium)
                    }
                }

                if (clue.primaryUrl.isNotBlank()) {
                    TextButton(
                        onClick = { launchUrl(clue.primaryUrl) },
                        contentPadding = PaddingValues(horizontal = 6.dp, vertical = 2.dp),
                    ) {
                        Text("打开", maxLines = 1, softWrap = false, style = MaterialTheme.typography.labelMedium)
                    }
                }
            }

            CopyableIdChipsRow(
                pid = clue.pid,
                authorId = clue.authorId,
                username = clue.artist,
                onCopy = copyField,
                compact = true,
            )

            if (followTarget != null && onFollowAction != null) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    AuthorFollowActionPill(
                        target = followTarget,
                        state = followState,
                        onClickFollow = { onFollowAction(followTarget) },
                        onClickUnfollow = { onUnfollowRequest?.invoke(followTarget) },
                        onClickConnectAccount = { onOpenSocialLogin?.invoke(followTarget.platform) },
                        onClickRetryOrWeb = { onRetryOrWebFollow?.invoke(followTarget) },
                        compact = true,
                    )
                }
            }
        }
    }
}

@Composable
private fun ClueInfoRow(label: String, value: String) {
    if (value.isBlank()) return
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.Top,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(64.dp),
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.weight(1f),
        )
    }
}

private fun copyTextToClipboard(context: Context, label: String, value: String) {
    if (value.isBlank()) return
    val cm = context.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager ?: return
    cm.setPrimaryClip(ClipData.newPlainText(label, value))
    Toast.makeText(context, "已复制$label", Toast.LENGTH_SHORT).show()
}
