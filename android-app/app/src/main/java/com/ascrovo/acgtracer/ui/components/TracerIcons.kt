package com.ascrovo.acgtracer.ui.components

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.PathFillType
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.graphics.vector.path
import androidx.compose.ui.unit.dp

object TracerIcons {

    val Search: ImageVector by lazy {
        vectorIcon("Search") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(11f, 4f)
                arcTo(7f, 7f, 0f, isMoreThanHalf = false, isPositiveArc = true, 11f, 18f)
                arcTo(7f, 7f, 0f, isMoreThanHalf = false, isPositiveArc = true, 11f, 4f)
                close()
                moveTo(20.5f, 20.5f)
                lineTo(16f, 16f)
            }
        }
    }

    val Sparkles: ImageVector by lazy {
        vectorIcon("Sparkles") {
            path(
                fill = SolidColor(Color.Black),
                pathFillType = PathFillType.NonZero,
            ) {
                // Center 4-point star
                moveTo(12f, 2.5f)
                lineTo(14.1f, 8.9f)
                lineTo(20.5f, 11f)
                lineTo(14.1f, 13.1f)
                lineTo(12f, 19.5f)
                lineTo(9.9f, 13.1f)
                lineTo(3.5f, 11f)
                lineTo(9.9f, 8.9f)
                close()
                // Small corner star
                moveTo(19f, 16f)
                lineTo(19.9f, 18.1f)
                lineTo(22f, 19f)
                lineTo(19.9f, 19.9f)
                lineTo(19f, 22f)
                lineTo(18.1f, 19.9f)
                lineTo(16f, 19f)
                lineTo(18.1f, 18.1f)
                close()
            }
        }
    }

    val ImagePick: ImageVector by lazy {
        vectorIcon("ImagePick") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(5f, 3f)
                horizontalLineTo(19f)
                arcTo(2f, 2f, 0f, isMoreThanHalf = false, isPositiveArc = true, 21f, 5f)
                verticalLineTo(19f)
                arcTo(2f, 2f, 0f, isMoreThanHalf = false, isPositiveArc = true, 19f, 21f)
                horizontalLineTo(5f)
                arcTo(2f, 2f, 0f, isMoreThanHalf = false, isPositiveArc = true, 3f, 19f)
                verticalLineTo(5f)
                arcTo(2f, 2f, 0f, isMoreThanHalf = false, isPositiveArc = true, 5f, 3f)
                close()
                moveTo(8.5f, 7f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 8.5f, 10f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 8.5f, 7f)
                close()
                moveTo(21f, 15.5f)
                lineTo(16.2f, 11.2f)
                lineTo(6.5f, 21f)
            }
        }
    }

    val Crop: ImageVector by lazy {
        vectorIcon("Crop") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(6.5f, 2.5f)
                verticalLineTo(16.5f)
                arcTo(1f, 1f, 0f, isMoreThanHalf = false, isPositiveArc = false, 7.5f, 17.5f)
                horizontalLineTo(21.5f)
                moveTo(2.5f, 6.5f)
                horizontalLineTo(16.5f)
                arcTo(1f, 1f, 0f, isMoreThanHalf = false, isPositiveArc = true, 17.5f, 7.5f)
                verticalLineTo(21.5f)
            }
        }
    }

    val Refresh: ImageVector by lazy {
        vectorIcon("Refresh") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(18.55f, 16.59f)
                arcTo(8f, 8f, 0f, isMoreThanHalf = true, isPositiveArc = true, 19.73f, 9.93f)
                moveTo(20f, 4.8f)
                lineTo(19.73f, 9.93f)
                lineTo(14.6f, 9.6f)
            }
        }
    }

    val Globe: ImageVector by lazy {
        vectorIcon("Globe") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.8f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3f)
                arcTo(9f, 9f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 21f)
                arcTo(9f, 9f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 3f)
                close()
                moveTo(3f, 12f)
                horizontalLineTo(21f)
                moveTo(12f, 3f)
                curveTo(15f, 6.2f, 15f, 17.8f, 12f, 21f)
                moveTo(12f, 3f)
                curveTo(9f, 6.2f, 9f, 17.8f, 12f, 21f)
            }
        }
    }

    val Settings: ImageVector by lazy {
        vectorIcon("Settings") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.8f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 9f)
                arcTo(3f, 3f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 15f)
                arcTo(3f, 3f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 9f)
                close()
                moveTo(9.82f, 5.66f)
                lineTo(10.05f, 2.81f)
                lineTo(13.95f, 2.81f)
                lineTo(14.18f, 5.66f)
                lineTo(16.40f, 6.94f)
                lineTo(18.98f, 5.71f)
                lineTo(20.94f, 9.09f)
                lineTo(18.58f, 10.72f)
                lineTo(18.58f, 13.28f)
                lineTo(20.94f, 14.91f)
                lineTo(18.98f, 18.29f)
                lineTo(16.40f, 17.06f)
                lineTo(14.18f, 18.34f)
                lineTo(13.95f, 21.19f)
                lineTo(10.05f, 21.19f)
                lineTo(9.82f, 18.34f)
                lineTo(7.60f, 17.06f)
                lineTo(5.02f, 18.29f)
                lineTo(3.06f, 14.91f)
                lineTo(5.42f, 13.28f)
                lineTo(5.42f, 10.72f)
                lineTo(3.06f, 9.09f)
                lineTo(5.02f, 5.71f)
                lineTo(7.60f, 6.94f)
                close()
            }
        }
    }

    val Server: ImageVector by lazy {
        vectorIcon("Server") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(4f, 4f)
                horizontalLineTo(20f)
                verticalLineTo(10f)
                horizontalLineTo(4f)
                close()
                moveTo(4f, 14f)
                horizontalLineTo(20f)
                verticalLineTo(20f)
                horizontalLineTo(4f)
                close()
                moveTo(7.5f, 7f)
                horizontalLineTo(7.6f)
                moveTo(7.5f, 17f)
                horizontalLineTo(7.6f)
            }
        }
    }

    val ShieldAlert: ImageVector by lazy {
        vectorIcon("ShieldAlert") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3f)
                lineTo(19.5f, 6f)
                verticalLineTo(11.5f)
                curveTo(19.5f, 16.2f, 16.3f, 19.8f, 12f, 21f)
                curveTo(7.7f, 19.8f, 4.5f, 16.2f, 4.5f, 11.5f)
                verticalLineTo(6f)
                close()
                moveTo(12f, 8.5f)
                verticalLineTo(12.5f)
                moveTo(12f, 15.8f)
                verticalLineTo(16f)
            }
        }
    }

    val ShareUpload: ImageVector by lazy {
        vectorIcon("ShareUpload") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 15f)
                verticalLineTo(4f)
                moveTo(8f, 8f)
                lineTo(12f, 4f)
                lineTo(16f, 8f)
                moveTo(5f, 15f)
                verticalLineTo(19f)
                arcTo(1f, 1f, 0f, isMoreThanHalf = false, isPositiveArc = false, 6f, 20f)
                horizontalLineTo(18f)
                arcTo(1f, 1f, 0f, isMoreThanHalf = false, isPositiveArc = false, 19f, 19f)
                verticalLineTo(15f)
            }
        }
    }

    val ArrowBack: ImageVector by lazy {
        vectorIcon("ArrowBack") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 2f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(19f, 12f)
                horizontalLineTo(5f)
                moveTo(11f, 6f)
                lineTo(5f, 12f)
                lineTo(11f, 18f)
            }
        }
    }

    val Bolt: ImageVector by lazy {
        vectorIcon("Bolt") {
            path(
                fill = SolidColor(Color.Black),
                pathFillType = PathFillType.NonZero,
            ) {
                moveTo(13.2f, 2f)
                lineTo(4.5f, 13.5f)
                horizontalLineTo(11.3f)
                lineTo(10.2f, 22f)
                lineTo(19.5f, 10.2f)
                horizontalLineTo(12.6f)
                close()
            }
        }
    }

    val OpenInNew: ImageVector by lazy {
        vectorIcon("OpenInNew") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(14f, 4f)
                horizontalLineTo(20f)
                verticalLineTo(10f)
                moveTo(10f, 14f)
                lineTo(20f, 4f)
                moveTo(19f, 14f)
                verticalLineTo(18.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 17.5f, 20f)
                horizontalLineTo(5.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 4f, 18.5f)
                verticalLineTo(6.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 5.5f, 5f)
                horizontalLineTo(10f)
            }
        }
    }

    val Copy: ImageVector by lazy {
        vectorIcon("Copy") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.8f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(10.5f, 9f)
                horizontalLineTo(19f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 20.5f, 10.5f)
                verticalLineTo(19.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 19f, 21f)
                horizontalLineTo(10.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 9f, 19.5f)
                verticalLineTo(10.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 10.5f, 9f)
                close()
                moveTo(6f, 15f)
                horizontalLineTo(5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 3.5f, 13.5f)
                verticalLineTo(4.5f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 5f, 3f)
                horizontalLineTo(14f)
                arcTo(1.5f, 1.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 15.5f, 4.5f)
                verticalLineTo(6f)
            }
        }
    }

    val Download: ImageVector by lazy {
        vectorIcon("Download") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 4f)
                verticalLineTo(15f)
                moveTo(7.5f, 10.5f)
                lineTo(12f, 15.5f)
                lineTo(16.5f, 10.5f)
                moveTo(4.5f, 19.5f)
                horizontalLineTo(19.5f)
            }
        }
    }

    val History: ImageVector by lazy {
        vectorIcon("History") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.85f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(3.5f, 12f)
                arcTo(8.5f, 8.5f, 0f, isMoreThanHalf = true, isPositiveArc = true, 6.2f, 18.2f)
                moveTo(3.5f, 7.5f)
                verticalLineTo(12f)
                horizontalLineTo(8f)
                moveTo(12f, 7.5f)
                verticalLineTo(12.2f)
                lineTo(15.2f, 14f)
            }
        }
    }

    val Star: ImageVector by lazy {
        vectorIcon("Star") {
            path(
                fill = SolidColor(Color.Black),
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.5f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3.2f)
                lineTo(14.7f, 8.6f)
                lineTo(20.6f, 9.5f)
                lineTo(16.3f, 13.7f)
                lineTo(17.3f, 19.6f)
                lineTo(12f, 16.8f)
                lineTo(6.7f, 19.6f)
                lineTo(7.7f, 13.7f)
                lineTo(3.4f, 9.5f)
                lineTo(9.3f, 8.6f)
                close()
            }
        }
    }

    val StarOutline: ImageVector by lazy {
        vectorIcon("StarOutline") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.8f,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 3.2f)
                lineTo(14.7f, 8.6f)
                lineTo(20.6f, 9.5f)
                lineTo(16.3f, 13.7f)
                lineTo(17.3f, 19.6f)
                lineTo(12f, 16.8f)
                lineTo(6.7f, 19.6f)
                lineTo(7.7f, 13.7f)
                lineTo(3.4f, 9.5f)
                lineTo(9.3f, 8.6f)
                close()
            }
        }
    }

    val Delete: ImageVector by lazy {
        vectorIcon("Delete") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.8f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(4.5f, 6.5f)
                horizontalLineTo(19.5f)
                moveTo(9f, 6.5f)
                verticalLineTo(4.5f)
                horizontalLineTo(15f)
                verticalLineTo(6.5f)
                moveTo(7f, 6.5f)
                lineTo(8f, 19.5f)
                horizontalLineTo(16f)
                lineTo(17f, 6.5f)
                moveTo(10.5f, 10.5f)
                verticalLineTo(16f)
                moveTo(13.5f, 10.5f)
                verticalLineTo(16f)
            }
        }
    }

    val Sun: ImageVector by lazy {
        vectorIcon("Sun") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(12f, 8f)
                arcTo(4f, 4f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 16f)
                arcTo(4f, 4f, 0f, isMoreThanHalf = false, isPositiveArc = true, 12f, 8f)
                close()
                moveTo(12f, 2.5f)
                verticalLineTo(4.7f)
                moveTo(12f, 19.3f)
                verticalLineTo(21.5f)
                moveTo(2.5f, 12f)
                horizontalLineTo(4.7f)
                moveTo(19.3f, 12f)
                horizontalLineTo(21.5f)
                moveTo(5.3f, 5.3f)
                lineTo(6.9f, 6.9f)
                moveTo(17.1f, 17.1f)
                lineTo(18.7f, 18.7f)
                moveTo(18.7f, 5.3f)
                lineTo(17.1f, 6.9f)
                moveTo(6.9f, 17.1f)
                lineTo(5.3f, 18.7f)
            }
        }
    }

    val Moon: ImageVector by lazy {
        vectorIcon("Moon") {
            path(
                stroke = SolidColor(Color.Black),
                strokeLineWidth = 1.9f,
                strokeLineCap = StrokeCap.Round,
                strokeLineJoin = StrokeJoin.Round,
            ) {
                moveTo(13.2f, 3.6f)
                arcTo(8.5f, 8.5f, 0f, isMoreThanHalf = true, isPositiveArc = false, 20.4f, 13.2f)
                arcTo(6.5f, 6.5f, 0f, isMoreThanHalf = false, isPositiveArc = true, 13.2f, 3.6f)
                close()
            }
        }
    }

    private fun vectorIcon(name: String, block: ImageVector.Builder.() -> Unit): ImageVector =
        ImageVector.Builder(
            name = name,
            defaultWidth = 24.dp,
            defaultHeight = 24.dp,
            viewportWidth = 24f,
            viewportHeight = 24f,
        ).apply(block).build()
}
