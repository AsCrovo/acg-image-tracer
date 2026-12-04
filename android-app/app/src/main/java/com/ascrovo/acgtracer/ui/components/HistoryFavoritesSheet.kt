package com.ascrovo.acgtracer.ui.components

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.PrimaryTabRow
import androidx.compose.material3.Surface
import androidx.compose.material3.Tab
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.ascrovo.acgtracer.data.FavoriteArtistEntry
import com.ascrovo.acgtracer.data.TraceHistoryEntry
import com.ascrovo.acgtracer.data.TraceHistoryLogic
import com.ascrovo.acgtracer.network.OriginalImageDownloader
import com.ascrovo.acgtracer.util.FollowCheckState
import com.ascrovo.acgtracer.util.FollowTarget
import com.ascrovo.acgtracer.util.FollowUiState
import com.ascrovo.acgtracer.util.SocialFollowLogic
import com.ascrovo.acgtracer.util.SocialPlatform
import com.ascrovo.acgtracer.util.WebResultExtractor
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HistoryFavoritesSheet(
    visible: Boolean,
    historyEntries: List<TraceHistoryEntry>,
    favoriteArtists: List<FavoriteArtistEntry>,
    onDismiss: () -> Unit,
    onToggleHistoryStar: (Long) -> Unit,
    onDeleteHistory: (Long) -> Unit,
    onClearUnstarredHistory: () -> Unit,
    onOpenUrl: (String) -> Unit,
    onCopyText: (label: String, value: String) -> Unit,
    onSaveFavoriteArtist: (artist: String, platform: String, url: String) -> Unit,
    onRemoveFavoriteArtist: (Long) -> Unit,
    onDownloadOriginal: ((sourceUrl: String, artist: String) -> Unit)? = null,
    isPixivLinked: Boolean = false,
    isXLinked: Boolean = false,
    resolveFollowState: ((FollowTarget) -> FollowUiState)? = null,
    onCheckFollow: ((FollowTarget) -> Unit)? = null,
    onFollowAction: ((FollowTarget) -> Unit)? = null,
    onUnfollowRequest: ((FollowTarget) -> Unit)? = null,
    onOpenSocialLogin: ((SocialPlatform) -> Unit)? = null,
    onRetryOrWebFollow: ((FollowTarget) -> Unit)? = null,
) {
    if (!visible) return

    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var selectedTab by remember { mutableIntStateOf(0) }
    var searchQuery by remember { mutableStateOf("") }
    var starredOnly by remember { mutableStateOf(false) }
    var showAddArtistDialog by remember { mutableStateOf(false) }
    var showClearConfirmDialog by remember { mutableStateOf(false) }

    val unstarredCount = remember(historyEntries) { historyEntries.count { !it.starred } }
    val starredCount = historyEntries.size - unstarredCount

    val favoriteArtistKeys = remember(favoriteArtists) {
        favoriteArtists.map { it.artistKey }.toHashSet()
    }

    val filteredHistory = remember(historyEntries, searchQuery, starredOnly) {
        TraceHistoryLogic.filterHistoryEntries(historyEntries, searchQuery, starredOnly)
    }

    val filteredArtists = remember(favoriteArtists, searchQuery) {
        val q = searchQuery.trim().lowercase()
        if (q.isEmpty()) favoriteArtists
        else favoriteArtists.filter {
            it.artistName.lowercase().contains(q) ||
                it.platform.lowercase().contains(q) ||
                it.note.lowercase().contains(q)
        }
    }

    ModalBottomSheet(
        onDismissRequest = onDismiss,
        sheetState = sheetState,
    ) {
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(max = 640.dp)
                .padding(horizontal = 16.dp)
                .padding(bottom = 16.dp),
            verticalArrangement = Arrangement.spacedBy(10.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween,
            ) {
                Text(
                    text = "溯源记录与画师收藏",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                )
                TextButton(onClick = onDismiss) {
                    Text("关闭")
                }
            }

            PrimaryTabRow(selectedTabIndex = selectedTab) {
                Tab(
                    selected = selectedTab == 0,
                    onClick = { selectedTab = 0 },
                    text = {
                        Text(
                            text = "历史 (${historyEntries.size})",
                            maxLines = 1,
                            softWrap = false,
                        )
                    },
                )
                Tab(
                    selected = selectedTab == 1,
                    onClick = { selectedTab = 1 },
                    text = {
                        Text(
                            text = "画师收藏 (${favoriteArtists.size})",
                            maxLines = 1,
                            softWrap = false,
                        )
                    },
                )
            }

            OutlinedTextField(
                value = searchQuery,
                onValueChange = { searchQuery = it },
                modifier = Modifier.fillMaxWidth(),
                singleLine = true,
                placeholder = {
                    Text(
                        text = if (selectedTab == 0) "按画师、文件名或平台筛选..." else "筛选画师名、平台或备注...",
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                },
            )

            if (selectedTab == 0) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.SpaceBetween,
                ) {
                    FilterChip(
                        selected = starredOnly,
                        onClick = { starredOnly = !starredOnly },
                        label = { Text("仅看星标") },
                    )
                    TextButton(
                        onClick = { showClearConfirmDialog = true },
                        enabled = unstarredCount > 0,
                    ) {
                        Text(
                            text = "清理未星标",
                            maxLines = 1,
                            softWrap = false,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                }

                if (filteredHistory.isEmpty()) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 36.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = if (historyEntries.isEmpty()) "暂无本地溯源记录" else "没有匹配的溯源记录",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                } else {
                    LazyColumn(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f, fill = false),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        items(filteredHistory, key = { it.id }) { entry ->
                            HistoryItemCard(
                                entry = entry,
                                isArtistFavorited = entry.artist.isNotBlank() &&
                                    TraceHistoryLogic.normalizeArtistKey(entry.artist) in favoriteArtistKeys,
                                onToggleStar = { onToggleHistoryStar(entry.id) },
                                onDelete = { onDeleteHistory(entry.id) },
                                onOpenUrl = onOpenUrl,
                                onCopyText = onCopyText,
                                onSaveArtist = {
                                    val parsedOpen = WebResultExtractor.parseSourceLink(entry.preferredOpenUrl)
                                    val effectiveAuthorId = entry.authorId.ifBlank { parsedOpen?.authorIdHint.orEmpty() }
                                    val effectivePlatform = entry.originalPlatform.ifBlank { entry.platform }
                                    onSaveFavoriteArtist(
                                        entry.artist,
                                        effectivePlatform,
                                        TraceHistoryLogic.guessArtistProfileUrl(
                                            entry.artist,
                                            effectivePlatform,
                                            entry.preferredOpenUrl,
                                            effectiveAuthorId,
                                        ),
                                    )
                                },
                                onDownloadOriginal = onDownloadOriginal,
                                isPixivLinked = isPixivLinked,
                                isXLinked = isXLinked,
                                resolveFollowState = resolveFollowState,
                                onCheckFollow = onCheckFollow,
                                onFollowAction = onFollowAction,
                                onUnfollowRequest = onUnfollowRequest,
                                onOpenSocialLogin = onOpenSocialLogin,
                                onRetryOrWebFollow = onRetryOrWebFollow,
                            )
                        }
                    }
                }
            } else {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    OutlinedButton(onClick = { showAddArtistDialog = true }) {
                        Text("手动添加画师")
                    }
                }

                if (filteredArtists.isEmpty()) {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(vertical = 36.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        Text(
                            text = if (favoriteArtists.isEmpty()) "暂未收藏画师" else "没有匹配的收藏画师",
                            style = MaterialTheme.typography.bodyMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                } else {
                    LazyColumn(
                        modifier = Modifier
                            .fillMaxWidth()
                            .weight(1f, fill = false),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        items(filteredArtists, key = { it.id }) { artist ->
                            FavoriteArtistCard(
                                entry = artist,
                                onOpenUrl = onOpenUrl,
                                onCopyName = { onCopyText("画师名称", artist.artistName) },
                                onRemove = { onRemoveFavoriteArtist(artist.id) },
                            )
                        }
                    }
                }
            }
        }
    }

    if (showAddArtistDialog) {
        AddFavoriteArtistDialog(
            onDismiss = { showAddArtistDialog = false },
            onConfirm = { name, platform, url ->
                onSaveFavoriteArtist(name, platform, url)
                showAddArtistDialog = false
            },
        )
    }

    if (showClearConfirmDialog) {
        AlertDialog(
            onDismissRequest = { showClearConfirmDialog = false },
            title = {
                Text(
                    text = "确认清理未星标记录？",
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            },
            text = {
                Text(
                    text = "将永久删除 $unstarredCount 条未星标历史记录（已星标的 $starredCount 条记录与画师收藏会完整保留），清理后无法恢复。",
                )
            },
            confirmButton = {
                Button(
                    onClick = {
                        showClearConfirmDialog = false
                        onClearUnstarredHistory()
                    },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = MaterialTheme.colorScheme.error,
                        contentColor = MaterialTheme.colorScheme.onError,
                    ),
                ) {
                    Text(
                        text = "确认清理",
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            },
            dismissButton = {
                TextButton(onClick = { showClearConfirmDialog = false }) {
                    Text(
                        text = "取消",
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            },
        )
    }
}

@Composable
private fun HistoryItemCard(
    entry: TraceHistoryEntry,
    isArtistFavorited: Boolean,
    onToggleStar: () -> Unit,
    onDelete: () -> Unit,
    onOpenUrl: (String) -> Unit,
    onCopyText: (String, String) -> Unit,
    onSaveArtist: () -> Unit,
    onDownloadOriginal: ((String, String) -> Unit)?,
    isPixivLinked: Boolean,
    isXLinked: Boolean,
    resolveFollowState: ((FollowTarget) -> FollowUiState)?,
    onCheckFollow: ((FollowTarget) -> Unit)?,
    onFollowAction: ((FollowTarget) -> Unit)?,
    onUnfollowRequest: ((FollowTarget) -> Unit)?,
    onOpenSocialLogin: ((SocialPlatform) -> Unit)?,
    onRetryOrWebFollow: ((FollowTarget) -> Unit)?,
) {
    val thumbBitmap by produceState<ImageBitmap?>(initialValue = null, key1 = entry.thumbPath) {
        value = if (entry.thumbPath.isNotBlank()) {
            withContext(Dispatchers.IO) {
                runCatching {
                    val file = File(entry.thumbPath)
                    if (file.exists()) BitmapFactory.decodeFile(file.absolutePath)?.asImageBitmap() else null
                }.getOrNull()
            }
        } else {
            null
        }
    }

    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceContainerHigh,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(
            modifier = Modifier.padding(10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(10.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Box(
                    modifier = Modifier
                        .size(64.dp)
                        .clip(RoundedCornerShape(8.dp))
                        .background(MaterialTheme.colorScheme.surfaceContainerHighest),
                    contentAlignment = Alignment.Center,
                ) {
                    val bmp = thumbBitmap
                    if (bmp != null) {
                        Image(
                            bitmap = bmp,
                            contentDescription = entry.displayName,
                            contentScale = ContentScale.Crop,
                            modifier = Modifier.matchParentSize(),
                        )
                    } else {
                        Text(
                            text = entry.platform.ifBlank { "图" }.take(4),
                            style = MaterialTheme.typography.labelSmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }

                Column(
                    modifier = Modifier.weight(1f),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    Text(
                        text = entry.title.ifBlank { entry.displayName },
                        style = MaterialTheme.typography.titleSmall,
                        fontWeight = FontWeight.SemiBold,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    if (entry.artist.isNotBlank()) {
                        Text(
                            text = "画师：${entry.artist}",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.primary,
                            maxLines = 1,
                            overflow = TextOverflow.Ellipsis,
                        )
                    }
                    val subtitle = buildString {
                        val platformLabel = if (entry.originalPlatform.isNotBlank() &&
                            !entry.originalPlatform.equals(entry.platform, ignoreCase = true)
                        ) {
                            "${entry.platform}→${entry.originalPlatform}"
                        } else {
                            entry.platform
                        }
                        if (platformLabel.isNotBlank()) append(platformLabel)
                        if (entry.similarity > 0) {
                            if (isNotEmpty()) append(" · ")
                            append("${entry.similarity}%")
                        }
                        if (entry.sourceMethod.isNotBlank()) {
                            if (isNotEmpty()) append(" · ")
                            append(WebResultExtractor.sourceMethodLabel(entry.sourceMethod))
                        }
                        if (isNotEmpty()) append(" · ")
                        append(formatTimestamp(entry.createdAtMs))
                    }
                    Text(
                        text = subtitle,
                        style = MaterialTheme.typography.labelSmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                }

                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconButton(onClick = onToggleStar, modifier = Modifier.size(34.dp)) {
                        Icon(
                            imageVector = if (entry.starred) TracerIcons.Star else TracerIcons.StarOutline,
                            contentDescription = if (entry.starred) "取消星标" else "加星保留",
                            tint = if (entry.starred) Color(0xFFFFC107) else MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                    IconButton(onClick = onDelete, modifier = Modifier.size(34.dp)) {
                        Icon(
                            imageVector = TracerIcons.Delete,
                            contentDescription = "删除记录",
                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
            }

            val parsedOpen = WebResultExtractor.parseSourceLink(entry.preferredOpenUrl)
            val effectivePid = entry.pid.ifBlank { parsedOpen?.pid.orEmpty() }
            val effectiveAuthorId = entry.authorId.ifBlank { parsedOpen?.authorIdHint.orEmpty() }
            val followTarget = SocialFollowLogic.resolveFollowTarget(
                platform = entry.platform,
                originalPlatform = entry.originalPlatform,
                authorId = effectiveAuthorId,
                artist = entry.artist,
                pid = effectivePid,
                primaryUrl = entry.preferredOpenUrl,
                secondaryUrl = entry.sourceUrl,
            )

            if (effectivePid.isNotBlank() || effectiveAuthorId.isNotBlank() || entry.artist.isNotBlank()) {
                CopyableIdChipsRow(
                    pid = effectivePid,
                    authorId = effectiveAuthorId,
                    username = entry.artist,
                    onCopy = onCopyText,
                    compact = true,
                )
            }

            if (followTarget != null && onFollowAction != null) {
                val linked = if (followTarget.platform == SocialPlatform.PIXIV) isPixivLinked else isXLinked
                val fState = if (!linked) {
                    FollowUiState(FollowCheckState.NOT_LINKED)
                } else {
                    resolveFollowState?.invoke(followTarget) ?: FollowUiState(FollowCheckState.IDLE)
                }
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.End,
                ) {
                    AuthorFollowActionPill(
                        target = followTarget,
                        state = fState,
                        onClickFollow = { onFollowAction(followTarget) },
                        onClickUnfollow = { onUnfollowRequest?.invoke(followTarget) },
                        onClickConnectAccount = { onOpenSocialLogin?.invoke(followTarget.platform) },
                        onClickRetryOrWeb = {
                            if (fState.state == FollowCheckState.IDLE && onCheckFollow != null) {
                                onCheckFollow(followTarget)
                            } else {
                                onRetryOrWebFollow?.invoke(followTarget)
                            }
                        },
                        compact = true,
                    )
                }
            }

            val openUrlTarget = entry.preferredOpenUrl
            val booruUrlTarget = entry.booruPostUrl
            val hdUrlTarget = listOf(openUrlTarget, entry.sourceUrl)
                .firstOrNull { it.isNotBlank() && OriginalImageDownloader.parseHdTargetUrl(it) != null }
                .orEmpty()

            if (openUrlTarget.isNotBlank() || entry.artist.isNotBlank()) {
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.5f))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    if (openUrlTarget.isNotBlank()) {
                        val openLabel = when {
                            entry.originalPlatform.isNotBlank() -> "打开${entry.originalPlatform}"
                            openUrlTarget.contains("pixiv.net", ignoreCase = true) -> "打开Pixiv"
                            openUrlTarget.contains("x.com/", ignoreCase = true) ||
                                openUrlTarget.contains("twitter.com/", ignoreCase = true) -> "打开X"
                            else -> "打开出处"
                        }
                        OutlinedButton(
                            onClick = { onOpenUrl(openUrlTarget) },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            modifier = Modifier
                                .weight(1f)
                                .defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                        ) {
                            Text(openLabel, maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (booruUrlTarget.isNotBlank()) {
                        OutlinedButton(
                            onClick = { onOpenUrl(booruUrlTarget) },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            modifier = Modifier.defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                        ) {
                            Text("图站", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (onDownloadOriginal != null && hdUrlTarget.isNotBlank()) {
                        OutlinedButton(
                            onClick = { onDownloadOriginal(hdUrlTarget, entry.artist) },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            modifier = Modifier
                                .weight(1f)
                                .defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                        ) {
                            Text("存原图", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                        }
                    }
                    if (entry.artist.isNotBlank()) {
                        OutlinedButton(
                            onClick = {
                                if (isArtistFavorited) {
                                    onCopyText("用户名", entry.artist)
                                } else {
                                    onSaveArtist()
                                }
                            },
                            contentPadding = PaddingValues(horizontal = 8.dp, vertical = 4.dp),
                            modifier = Modifier
                                .weight(1f)
                                .defaultMinSize(minWidth = 1.dp, minHeight = 34.dp),
                        ) {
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
        }
    }
}

@Composable
private fun FavoriteArtistCard(
    entry: FavoriteArtistEntry,
    onOpenUrl: (String) -> Unit,
    onCopyName: () -> Unit,
    onRemove: () -> Unit,
) {
    Surface(
        shape = RoundedCornerShape(12.dp),
        color = MaterialTheme.colorScheme.surfaceContainerHigh,
        modifier = Modifier.fillMaxWidth(),
    ) {
        Row(
            modifier = Modifier.padding(12.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Column(modifier = Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = entry.artistName,
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
                val meta = buildString {
                    if (entry.platform.isNotBlank()) append(entry.platform)
                    if (entry.note.isNotBlank()) {
                        if (isNotEmpty()) append(" · ")
                        append(entry.note)
                    }
                }.ifBlank { "已收藏画师" }
                Text(
                    text = meta,
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                )
            }

            if (entry.profileUrl.isNotBlank()) {
                TextButton(onClick = { onOpenUrl(entry.profileUrl) }) {
                    Text("主页", maxLines = 1, softWrap = false)
                }
            }
            TextButton(onClick = onCopyName) {
                Text("复制", maxLines = 1, softWrap = false)
            }
            IconButton(onClick = onRemove, modifier = Modifier.size(32.dp)) {
                Icon(
                    imageVector = TracerIcons.Delete,
                    contentDescription = "取消收藏",
                    modifier = Modifier.size(18.dp),
                )
            }
        }
    }
}

@Composable
private fun AddFavoriteArtistDialog(
    onDismiss: () -> Unit,
    onConfirm: (name: String, platform: String, url: String) -> Unit,
) {
    var name by remember { mutableStateOf("") }
    var platform by remember { mutableStateOf("Pixiv") }
    var url by remember { mutableStateOf("") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("添加收藏画师") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text("画师名称 / ID *") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = platform,
                    onValueChange = { platform = it },
                    label = { Text("平台 (Pixiv / Danbooru / X)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                OutlinedTextField(
                    value = url,
                    onValueChange = { url = it },
                    label = { Text("主页链接 (留空自动生成搜索页)") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                onClick = { onConfirm(name.trim(), platform.trim(), url.trim()) },
                enabled = name.trim().isNotEmpty(),
            ) {
                Text("保存")
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text("取消")
            }
        },
    )
}

private fun formatTimestamp(ms: Long): String {
    if (ms <= 0L) return ""
    return SimpleDateFormat("MM-dd HH:mm", Locale.getDefault()).format(Date(ms))
}
