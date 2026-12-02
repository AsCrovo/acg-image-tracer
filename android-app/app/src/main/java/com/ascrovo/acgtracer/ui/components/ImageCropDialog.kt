package com.ascrovo.acgtracer.ui.components

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil3.compose.AsyncImage
import com.ascrovo.acgtracer.util.NormalizedCropRect
import com.ascrovo.acgtracer.util.PreparedSearchImage
import kotlin.math.abs
import kotlin.math.min

private enum class DragHandle { NONE, TL, TR, BL, BR, MOVE }

@Composable
fun ImageCropDialog(
    image: PreparedSearchImage,
    onDismiss: () -> Unit,
    onConfirmCrop: (NormalizedCropRect) -> Unit,
) {
    var left by remember(image.id) { mutableFloatStateOf(image.cropRect.left) }
    var top by remember(image.id) { mutableFloatStateOf(image.cropRect.top) }
    var right by remember(image.id) { mutableFloatStateOf(image.cropRect.right) }
    var bottom by remember(image.id) { mutableFloatStateOf(image.cropRect.bottom) }

    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier
                .fillMaxSize()
                .padding(12.dp),
            shape = RoundedCornerShape(16.dp),
            color = MaterialTheme.colorScheme.surface,
        ) {
            Column(modifier = Modifier.fillMaxSize().padding(14.dp)) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        text = "裁剪 / 去黑边重搜",
                        style = MaterialTheme.typography.titleMedium,
                    )
                    TextButton(onClick = onDismiss) {
                        Text("取消")
                    }
                }

                Text(
                    text = "拖动四角控制点或选框中心，去掉截图状态栏/水印后准确率大幅提升",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                Spacer(modifier = Modifier.height(10.dp))

                BoxWithConstraints(
                    modifier = Modifier
                        .weight(1f)
                        .fillMaxWidth()
                        .background(Color(0xFF101218), RoundedCornerShape(12.dp)),
                    contentAlignment = Alignment.Center,
                ) {
                    val boxW = constraints.maxWidth.toFloat()
                    val boxH = constraints.maxHeight.toFloat()
                    val imgW = image.width.coerceAtLeast(1).toFloat()
                    val imgH = image.height.coerceAtLeast(1).toFloat()
                    val scale = min(boxW / imgW, boxH / imgH)
                    val dispW = imgW * scale
                    val dispH = imgH * scale
                    val offsetX = (boxW - dispW) / 2f
                    val offsetY = (boxH - dispH) / 2f
                    val touchSlopPx = with(LocalDensity.current) { 28.dp.toPx() }

                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .pointerInput(dispW, dispH) {
                                var activeHandle = DragHandle.NONE
                                detectDragGestures(
                                    onDragStart = { pos ->
                                        val lx = offsetX + left * dispW
                                        val ty = offsetY + top * dispH
                                        val rx = offsetX + right * dispW
                                        val by = offsetY + bottom * dispH
                                        activeHandle = when {
                                            abs(pos.x - lx) < touchSlopPx && abs(pos.y - ty) < touchSlopPx -> DragHandle.TL
                                            abs(pos.x - rx) < touchSlopPx && abs(pos.y - ty) < touchSlopPx -> DragHandle.TR
                                            abs(pos.x - lx) < touchSlopPx && abs(pos.y - by) < touchSlopPx -> DragHandle.BL
                                            abs(pos.x - rx) < touchSlopPx && abs(pos.y - by) < touchSlopPx -> DragHandle.BR
                                            pos.x in lx..rx && pos.y in ty..by -> DragHandle.MOVE
                                            else -> DragHandle.NONE
                                        }
                                    },
                                    onDragEnd = { activeHandle = DragHandle.NONE },
                                    onDragCancel = { activeHandle = DragHandle.NONE },
                                ) { change, dragAmount ->
                                    change.consume()
                                    if (dispW <= 1f || dispH <= 1f) return@detectDragGestures
                                    val dx = dragAmount.x / dispW
                                    val dy = dragAmount.y / dispH
                                    val minSize = 0.08f
                                    when (activeHandle) {
                                        DragHandle.TL -> {
                                            left = (left + dx).coerceIn(0f, right - minSize)
                                            top = (top + dy).coerceIn(0f, bottom - minSize)
                                        }
                                        DragHandle.TR -> {
                                            right = (right + dx).coerceIn(left + minSize, 1f)
                                            top = (top + dy).coerceIn(0f, bottom - minSize)
                                        }
                                        DragHandle.BL -> {
                                            left = (left + dx).coerceIn(0f, right - minSize)
                                            bottom = (bottom + dy).coerceIn(top + minSize, 1f)
                                        }
                                        DragHandle.BR -> {
                                            right = (right + dx).coerceIn(left + minSize, 1f)
                                            bottom = (bottom + dy).coerceIn(top + minSize, 1f)
                                        }
                                        DragHandle.MOVE -> {
                                            val w = right - left
                                            val h = bottom - top
                                            val newL = (left + dx).coerceIn(0f, 1f - w)
                                            val newT = (top + dy).coerceIn(0f, 1f - h)
                                            left = newL
                                            right = newL + w
                                            top = newT
                                            bottom = newT + h
                                        }
                                        DragHandle.NONE -> Unit
                                    }
                                }
                            },
                    ) {
                        AsyncImage(
                            model = image.originalFile,
                            contentDescription = "裁剪原图",
                            contentScale = ContentScale.Fit,
                            modifier = Modifier.fillMaxSize(),
                        )

                        Canvas(modifier = Modifier.fillMaxSize()) {
                            val lx = offsetX + left * dispW
                            val ty = offsetY + top * dispH
                            val rx = offsetX + right * dispW
                            val by = offsetY + bottom * dispH

                            val mask = Color(0x88000000)
                            // Top, bottom, left, right dark scrim around crop rect
                            drawRect(mask, Offset.Zero, Size(size.width, ty))
                            drawRect(mask, Offset(0f, by), Size(size.width, size.height - by))
                            drawRect(mask, Offset(0f, ty), Size(lx, by - ty))
                            drawRect(mask, Offset(rx, ty), Size(size.width - rx, by - ty))

                            drawRect(
                                color = Color(0xFFFFCA28),
                                topLeft = Offset(lx, ty),
                                size = Size(rx - lx, by - ty),
                                style = Stroke(width = 3.dp.toPx()),
                            )

                            val r = 7.dp.toPx()
                            listOf(
                                Offset(lx, ty),
                                Offset(rx, ty),
                                Offset(lx, by),
                                Offset(rx, by),
                            ).forEach { corner ->
                                drawCircle(color = Color(0xFFFFCA28), radius = r, center = corner)
                            }
                        }
                    }
                }

                Spacer(modifier = Modifier.height(10.dp))

                FlowRow(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    OutlinedButton(
                        onClick = {
                            left = 0f
                            right = 1f
                            top = 0.07f
                            bottom = 0.92f
                        },
                        modifier = Modifier.heightIn(min = 40.dp),
                    ) {
                        Text("去截图边栏", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                    }
                    OutlinedButton(
                        onClick = {
                            left = 0.15f
                            right = 0.85f
                            top = 0.15f
                            bottom = 0.85f
                        },
                        modifier = Modifier.heightIn(min = 40.dp),
                    ) {
                        Text("居中框选", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                    }
                    OutlinedButton(
                        onClick = {
                            left = 0f
                            top = 0f
                            right = 1f
                            bottom = 1f
                        },
                        modifier = Modifier.heightIn(min = 40.dp),
                    ) {
                        Text("还原全图", maxLines = 1, softWrap = false, overflow = TextOverflow.Ellipsis)
                    }
                }

                Spacer(modifier = Modifier.height(8.dp))

                Button(
                    onClick = {
                        onConfirmCrop(NormalizedCropRect(left, top, right, bottom))
                    },
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    Text("确认裁剪并全部并行重搜")
                }
            }
        }
    }
}
