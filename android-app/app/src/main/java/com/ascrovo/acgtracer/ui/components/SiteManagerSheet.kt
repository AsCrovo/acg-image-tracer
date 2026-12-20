package com.ascrovo.acgtracer.ui.components

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.defaultMinSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.FilterChip
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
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
import androidx.compose.ui.unit.dp
import com.ascrovo.acgtracer.data.SauceNaoKeySupport
import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.UploadStrategy

@Composable
fun SiteManagerSheet(
    sites: List<SearchSiteConfig>,
    onDismiss: () -> Unit,
    onSaveSites: (List<SearchSiteConfig>) -> Unit,
    onResetBuiltIns: () -> Unit,
) {
    val context = LocalContext.current
    val sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)
    var editableSites by remember(sites) { mutableStateOf(sites.sortedBy { it.order }) }

    var showAddForm by remember { mutableStateOf(false) }
    var newName by remember { mutableStateOf("") }
    var newUrl by remember { mutableStateOf("https://") }
    var newSelector by remember { mutableStateOf("input[type='file']") }
    var newAutoSubmit by remember { mutableStateOf(true) }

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
                Text(
                    text = "识图网站管理",
                    style = MaterialTheme.typography.titleLarge,
                    fontWeight = FontWeight.Bold,
                    maxLines = 1,
                    overflow = TextOverflow.Ellipsis,
                    modifier = Modifier.weight(1f),
                )
                TextButton(
                    onClick = {
                        onResetBuiltIns()
                        onDismiss()
                    },
                ) {
                    Text("恢复默认", maxLines = 1, softWrap = false)
                }
            }

            Text(
                text = "所有开启的网站会在分享图片后同时后台加载并自动填入图片；建议日常保持 5~7 个主力站点以兼顾速度与内存。",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )

            editableSites.forEachIndexed { index, site ->
                Card(
                    colors = CardDefaults.cardColors(
                        containerColor = MaterialTheme.colorScheme.surfaceContainerLow,
                    ),
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 12.dp, vertical = 8.dp),
                    ) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(6.dp),
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Row(
                                    verticalAlignment = Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                                ) {
                                    Text(
                                        text = site.name,
                                        style = MaterialTheme.typography.titleSmall,
                                        fontWeight = FontWeight.SemiBold,
                                    )
                                    if (site.badge.isNotBlank()) {
                                        Text(
                                            text = "[${site.badge}]",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.primary,
                                        )
                                    }
                                }
                                Text(
                                    text = site.url,
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    maxLines = 1,
                                )
                            }

                            if (index > 0) {
                                TextButton(
                                    onClick = {
                                        val mutable = editableSites.toMutableList()
                                        val tmp = mutable[index - 1]
                                        mutable[index - 1] = mutable[index]
                                        mutable[index] = tmp
                                        editableSites = mutable
                                        onSaveSites(mutable)
                                    },
                                    contentPadding = PaddingValues(horizontal = 4.dp),
                                    modifier = Modifier.defaultMinSize(minWidth = 28.dp),
                                ) { Text("↑") }
                            }
                            if (index < editableSites.lastIndex) {
                                TextButton(
                                    onClick = {
                                        val mutable = editableSites.toMutableList()
                                        val tmp = mutable[index + 1]
                                        mutable[index + 1] = mutable[index]
                                        mutable[index] = tmp
                                        editableSites = mutable
                                        onSaveSites(mutable)
                                    },
                                    contentPadding = PaddingValues(horizontal = 4.dp),
                                    modifier = Modifier.defaultMinSize(minWidth = 28.dp),
                                ) { Text("↓") }
                            }
                            if (!site.isBuiltIn) {
                                TextButton(
                                    onClick = {
                                        val next = editableSites.filterNot { it.id == site.id }
                                        editableSites = next
                                        onSaveSites(next)
                                    },
                                    contentPadding = PaddingValues(horizontal = 4.dp),
                                    modifier = Modifier.defaultMinSize(minWidth = 28.dp),
                                ) { Text("删", color = MaterialTheme.colorScheme.error) }
                            }
                            Switch(
                                checked = site.enabled,
                                onCheckedChange = { checked ->
                                    val next = editableSites.map {
                                        if (it.id == site.id) it.copy(enabled = checked) else it
                                    }
                                    editableSites = next
                                    onSaveSites(next)
                                },
                            )
                        }
                        if (site.enabled) {
                            FilterChip(
                                selected = site.lazyOnSelect,
                                onClick = {
                                    val next = editableSites.map {
                                        if (it.id == site.id) it.copy(lazyOnSelect = !it.lazyOnSelect) else it
                                    }
                                    editableSites = next
                                    onSaveSites(next)
                                },
                                label = {
                                    Text(
                                        text = if (site.lazyOnSelect) "已开启：点到此标签再搜(省限额)" else "默认后台并行开搜（点此切换按需搜索）",
                                        style = MaterialTheme.typography.labelSmall,
                                        maxLines = 1,
                                        overflow = TextOverflow.Ellipsis,
                                    )
                                },
                            )
                        }
                        if (site.id == "saucenao") {
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                verticalAlignment = Alignment.CenterVertically,
                                horizontalArrangement = Arrangement.spacedBy(6.dp),
                            ) {
                                Text(
                                    text = "免费注册账号并在 API 页面复制 Key 填入「设置 → SauceNAO API Key」，可提升每 30 秒及每日请求额度。",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                    modifier = Modifier.weight(1f),
                                )
                                TextButton(
                                    onClick = {
                                        openExternalUrl(
                                            context = context,
                                            url = SauceNaoKeySupport.API_PAGE_URL,
                                            preferNativeApp = false,
                                        )
                                    },
                                    contentPadding = PaddingValues(horizontal = 4.dp),
                                ) {
                                    Text("获取 Key", maxLines = 1, softWrap = false)
                                }
                            }
                        }
                    }
                }
            }

            HorizontalDivider()

            if (!showAddForm) {
                OutlinedButton(
                    onClick = { showAddForm = true },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("+ 添加自定义识图网站")
                }
            } else {
                Card(
                    colors = CardDefaults.cardColors(
                        containerColor = MaterialTheme.colorScheme.surfaceContainer,
                    ),
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        Text("新增自定义识图网站", style = MaterialTheme.typography.titleSmall)
                        OutlinedTextField(
                            value = newName,
                            onValueChange = { newName = it },
                            label = { Text("网站名称（如：二次元搜图）") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = newUrl,
                            onValueChange = { newUrl = it },
                            label = { Text("识图主页 URL") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        OutlinedTextField(
                            value = newSelector,
                            onValueChange = { newSelector = it },
                            label = { Text("上传输入框 CSS 选择器（默认自动探测）") },
                            singleLine = true,
                            modifier = Modifier.fillMaxWidth(),
                        )
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text("注入图片后尝试自动提交表单", style = MaterialTheme.typography.bodyMedium)
                            Switch(checked = newAutoSubmit, onCheckedChange = { newAutoSubmit = it })
                        }
                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = { showAddForm = false },
                                modifier = Modifier.weight(1f),
                            ) { Text("取消") }
                            Button(
                                onClick = {
                                    val cleanName = newName.trim()
                                    val cleanUrl = newUrl.trim()
                                    if (cleanName.isNotEmpty() && cleanUrl.startsWith("http")) {
                                        val added = SearchSiteConfig(
                                            id = "custom_${System.currentTimeMillis()}",
                                            name = cleanName,
                                            url = cleanUrl,
                                            enabled = true,
                                            order = editableSites.size,
                                            isBuiltIn = false,
                                            badge = "自定义",
                                            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
                                            inputSelector = newSelector.trim().ifEmpty { "input[type='file']" },
                                            autoSubmitForm = newAutoSubmit,
                                        )
                                        val next = editableSites + added
                                        editableSites = next
                                        onSaveSites(next)
                                        newName = ""
                                        newUrl = "https://"
                                        showAddForm = false
                                    }
                                },
                                modifier = Modifier.weight(1f),
                            ) { Text("保存并启用") }
                        }
                    }
                }
            }

            Spacer(modifier = Modifier.height(8.dp))
        }
    }
}
