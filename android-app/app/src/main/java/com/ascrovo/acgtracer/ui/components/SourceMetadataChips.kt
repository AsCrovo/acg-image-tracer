package com.ascrovo.acgtracer.ui.components

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp

private data class CopyableField(
    val label: String,
    val displayText: String,
    val rawValue: String,
)

/**
 * Renders separate one-tap copy pills for PID, author ID, and artist/username.
 */
@Composable
fun CopyableIdChipsRow(
    pid: String,
    authorId: String,
    username: String,
    onCopy: (label: String, value: String) -> Unit,
    compact: Boolean = false,
    modifier: Modifier = Modifier,
) {
    val cleanPid = pid.trim()
    val cleanAuthorId = authorId.trim()
    val cleanUsername = username.trim()

    val fields = buildList {
        if (cleanPid.isNotEmpty()) {
            add(CopyableField("PID", "PID: $cleanPid", cleanPid))
        }
        if (cleanAuthorId.isNotEmpty()) {
            add(CopyableField("作者ID", "作者ID: $cleanAuthorId", cleanAuthorId))
        }
        if (cleanUsername.isNotEmpty()) {
            add(CopyableField("用户名", "用户名: $cleanUsername", cleanUsername))
        }
    }
    if (fields.isEmpty()) return

    val hSpacing = if (compact) 5.dp else 6.dp
    val hPad = if (compact) 7.dp else 9.dp
    val vPad = if (compact) 3.dp else 5.dp
    val iconSize = if (compact) 11.dp else 13.dp

    FlowRow(
        modifier = modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.spacedBy(hSpacing),
        verticalArrangement = Arrangement.spacedBy(hSpacing),
    ) {
        fields.forEach { f ->
            Surface(
                shape = RoundedCornerShape(50),
                color = MaterialTheme.colorScheme.secondaryContainer.copy(alpha = 0.65f),
                border = BorderStroke(
                    1.dp,
                    MaterialTheme.colorScheme.outlineVariant.copy(alpha = 0.55f),
                ),
                modifier = Modifier.clickable { onCopy(f.label, f.rawValue) },
            ) {
                Row(
                    modifier = Modifier.padding(horizontal = hPad, vertical = vPad),
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(4.dp),
                ) {
                    Icon(
                        imageVector = TracerIcons.Copy,
                        contentDescription = "复制${f.label}",
                        tint = MaterialTheme.colorScheme.primary,
                        modifier = Modifier.size(iconSize),
                    )
                    Text(
                        text = f.displayText,
                        style = MaterialTheme.typography.labelSmall,
                        fontWeight = FontWeight.Medium,
                        color = MaterialTheme.colorScheme.onSecondaryContainer,
                        maxLines = 1,
                        softWrap = false,
                        overflow = TextOverflow.Ellipsis,
                    )
                }
            }
        }
    }
}

@Composable
fun CopyableInfoRow(
    label: String,
    value: String,
    copyLabel: String = label,
    copyValue: String = value,
    onCopy: ((label: String, value: String) -> Unit)? = null,
) {
    if (value.isBlank()) return
    Row(
        modifier = Modifier
            .fillMaxWidth()
            .then(
                if (onCopy != null && copyValue.isNotBlank()) {
                    Modifier.clickable { onCopy(copyLabel, copyValue) }
                } else {
                    Modifier
                },
            ),
        horizontalArrangement = Arrangement.spacedBy(10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
            modifier = Modifier.width(72.dp),
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            fontWeight = FontWeight.Medium,
            modifier = Modifier.weight(1f),
        )
        if (onCopy != null && copyValue.isNotBlank()) {
            Icon(
                imageVector = TracerIcons.Copy,
                contentDescription = "复制$copyLabel",
                tint = MaterialTheme.colorScheme.primary,
                modifier = Modifier
                    .padding(2.dp)
                    .size(14.dp),
            )
        }
    }
}
