package com.ascrovo.acgtracer.util

import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.provider.OpenableColumns
import androidx.core.content.FileProvider
import androidx.exifinterface.media.ExifInterface
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import kotlin.math.max
import kotlin.math.roundToInt

data class NormalizedCropRect(
    val left: Float = 0f,
    val top: Float = 0f,
    val right: Float = 1f,
    val bottom: Float = 1f,
) {
    val isFullImage: Boolean
        get() = left <= 0.005f && top <= 0.005f && right >= 0.995f && bottom >= 0.995f
}

data class PreparedSearchImage(
    val id: String,
    val displayName: String,
    val originalFile: File,
    val webSearchFile: File,
    val aiUploadFile: File,
    val webContentUri: Uri,
    val width: Int,
    val height: Int,
    val cropRect: NormalizedCropRect = NormalizedCropRect(),
    val filenameClue: FilenameClue = FilenameClue(),
)

object ShareImageIngestor {

    private const val CACHE_SUBDIR = "shared_images"

    fun extractUrisFromIntent(intent: Intent?): List<Uri> {
        if (intent == null) return emptyList()
        val action = intent.action ?: return emptyList()
        val uris = linkedSetOf<Uri>()

        when (action) {
            Intent.ACTION_SEND -> {
                val streamUri = getParcelableUri(intent, Intent.EXTRA_STREAM)
                if (streamUri != null) uris += streamUri
            }
            Intent.ACTION_SEND_MULTIPLE -> {
                val list = getParcelableUriList(intent, Intent.EXTRA_STREAM)
                uris += list
            }
        }

        val clip = intent.clipData
        if (clip != null) {
            for (i in 0 until clip.itemCount) {
                clip.getItemAt(i)?.uri?.let { uris += it }
            }
        }
        intent.data?.let { uris += it }
        return uris.toList()
    }

    @Suppress("DEPRECATION")
    private fun getParcelableUri(intent: Intent, key: String): Uri? =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableExtra(key, Uri::class.java)
        } else {
            intent.getParcelableExtra(key)
        }

    @Suppress("DEPRECATION")
    private fun getParcelableUriList(intent: Intent, key: String): List<Uri> =
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent.getParcelableArrayListExtra(key, Uri::class.java).orEmpty()
        } else {
            intent.getParcelableArrayListExtra<Uri>(key).orEmpty()
        }

    /**
     * Reads the sender-supplied original file name out of a share intent.
     *
     * Only meaningful for a single-image [Intent.ACTION_SEND]: a multi-image share has no way to
     * say which name belongs to which picture, so it is ignored there rather than guessed at.
     * Returns `null` whenever the value is missing or does not survive sanitising, which is exactly
     * when the caller should keep using the `ContentResolver` display name.
     */
    fun extractOriginalFilenameHint(intent: Intent?, uriCount: Int): String? {
        if (intent == null || uriCount != 1) return null
        if (intent.action != Intent.ACTION_SEND) return null
        val raw = runCatching {
            intent.getStringExtra(SourceAppContract.EXTRA_ORIGINAL_FILENAME)
        }.getOrNull()
        return SourceAppContract.sanitizeOriginalFilename(raw)
    }

    /**
     * Immediately copies Android ContentResolver streams into private cache
     * before temporary URI permissions expire, then generates WebView and AI variants.
     *
     * [originalFilenameHint] is the sender-supplied file name from
     * [SourceAppContract.EXTRA_ORIGINAL_FILENAME]. A `FileProvider` or MediaStore URI does not
     * reliably preserve the real name, and the name is what makes the local filename parser hit
     * instantly, so it takes priority over what the resolver reports - after being sanitised, and
     * only for a single-image share. When it is absent the old resolver path runs unchanged, so
     * shares from the gallery, WeChat, QQ or a browser behave exactly as before.
     */
    suspend fun ingestUris(
        context: Context,
        uris: List<Uri>,
        originalFilenameHint: String? = null,
    ): List<PreparedSearchImage> =
        withContext(Dispatchers.IO) {
            val dir = File(context.cacheDir, CACHE_SUBDIR).apply { mkdirs() }
            // Keep cache tidy (max 24 recent files)
            dir.listFiles()
                ?.sortedByDescending { it.lastModified() }
                ?.drop(24)
                ?.forEach { runCatching { it.delete() } }

            val results = mutableListOf<PreparedSearchImage>()
            uris.forEachIndexed { idx, uri ->
                runCatching {
                    val ts = System.currentTimeMillis()
                    val baseId = "${ts}_$idx"
                    val rawCopy = File(dir, "raw_$baseId.bin")
                    context.contentResolver.openInputStream(uri)?.use { input ->
                        FileOutputStream(rawCopy).use { output -> input.copyTo(output) }
                    } ?: return@runCatching

                    val decoded = decodeNormalizedBitmap(rawCopy)
                    rawCopy.delete()
                    if (decoded == null) return@runCatching

                    try {
                        val origFile = File(dir, "orig_$baseId.jpg")
                        saveJpeg(decoded, origFile, maxSide = 2560, quality = 94)

                        val webFile = File(dir, "web_$baseId.jpg")
                        saveJpeg(decoded, webFile, maxSide = 1280, quality = 88)

                        val aiFile = File(dir, "ai_$baseId.jpg")
                        saveJpeg(decoded, aiFile, maxSide = 1024, quality = 82)

                        val fileUri = FileProvider.getUriForFile(
                            context,
                            "${context.packageName}.fileprovider",
                            webFile,
                        )
                        val resolvedName = SourceAppContract.pickDisplayName(
                            extraFilename = if (uris.size == 1) originalFilenameHint else null,
                            resolverName = resolveDisplayName(
                                context,
                                uri,
                                fallback = "share_$baseId.jpg",
                            ),
                            fallback = "share_$baseId.jpg",
                        )
                        val clue = FilenameSourceParser.parse(resolvedName)
                        results += PreparedSearchImage(
                            id = baseId,
                            displayName = resolvedName,
                            originalFile = origFile,
                            webSearchFile = webFile,
                            aiUploadFile = aiFile,
                            webContentUri = fileUri,
                            width = decoded.width,
                            height = decoded.height,
                            filenameClue = clue,
                        )
                    } finally {
                        decoded.recycle()
                    }
                }
            }
            results
        }

    suspend fun applyCrop(
        context: Context,
        source: PreparedSearchImage,
        cropRect: NormalizedCropRect,
    ): PreparedSearchImage = withContext(Dispatchers.IO) {
        val dir = File(context.cacheDir, CACHE_SUBDIR).apply { mkdirs() }
        val bmp = BitmapFactory.decodeFile(source.originalFile.absolutePath)
            ?: return@withContext source

        try {
            val l = (cropRect.left.coerceIn(0f, 0.95f) * bmp.width).roundToInt()
            val t = (cropRect.top.coerceIn(0f, 0.95f) * bmp.height).roundToInt()
            val r = (cropRect.right.coerceIn(cropRect.left + 0.05f, 1f) * bmp.width).roundToInt()
            val b = (cropRect.bottom.coerceIn(cropRect.top + 0.05f, 1f) * bmp.height).roundToInt()
            val w = (r - l).coerceAtLeast(16)
            val h = (b - t).coerceAtLeast(16)

            val cropped = if (cropRect.isFullImage) {
                bmp
            } else {
                Bitmap.createBitmap(bmp, l, t, w, h)
            }
            try {
                val ts = System.currentTimeMillis()
                val webFile = File(dir, "web_crop_${source.id}_$ts.jpg")
                saveJpeg(cropped, webFile, maxSide = 1280, quality = 88)

                val aiFile = File(dir, "ai_crop_${source.id}_$ts.jpg")
                saveJpeg(cropped, aiFile, maxSide = 1024, quality = 82)

                val fileUri = FileProvider.getUriForFile(
                    context,
                    "${context.packageName}.fileprovider",
                    webFile,
                )
                source.copy(
                    webSearchFile = webFile,
                    aiUploadFile = aiFile,
                    webContentUri = fileUri,
                    cropRect = cropRect,
                )
            } finally {
                if (cropped !== bmp) cropped.recycle()
            }
        } finally {
            bmp.recycle()
        }
    }

    private fun resolveDisplayName(context: Context, uri: Uri, fallback: String): String {
        val queriedDisplayName = queryStringColumn(context, uri, OpenableColumns.DISPLAY_NAME)
        val candidate = queriedDisplayName?.takeIf { it.isNotBlank() }
            ?: queryStringColumn(context, uri, MediaStore.MediaColumns.DATA)?.takeIf { it.isNotBlank() }
            ?: if ("file".equals(uri.scheme, ignoreCase = true)) {
                uri.path
            } else {
                runCatching { Uri.decode(uri.lastPathSegment) }.getOrNull() ?: uri.lastPathSegment
            }

        return extractFileNameFromPath(candidate).ifBlank { fallback }
    }

    private fun queryStringColumn(context: Context, uri: Uri, column: String): String? = runCatching {
        context.contentResolver.query(
            uri,
            arrayOf(column),
            null,
            null,
            null,
        )?.use { cursor ->
            val idx = cursor.getColumnIndex(column)
            if (idx >= 0 && cursor.moveToFirst()) cursor.getString(idx) else null
        }
    }.getOrNull()

    fun extractFileNameFromPath(rawPath: String?): String {
        if (rawPath.isNullOrBlank()) return ""
        return rawPath
            .substringBefore('?')
            .substringBefore('#')
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .substringAfterLast(':')
            .replace(Regex("""[\r\n\t]+"""), "")
            .trim()
    }

    private fun decodeNormalizedBitmap(file: File): Bitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(file.absolutePath, bounds)
        if (bounds.outWidth <= 0 || bounds.outHeight <= 0) return null

        val maxDim = max(bounds.outWidth, bounds.outHeight)
        var sample = 1
        while (maxDim / sample > 2800) {
            sample *= 2
        }

        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        val rawBmp = BitmapFactory.decodeFile(file.absolutePath, opts) ?: return null

        val orientation = runCatching {
            ExifInterface(file.absolutePath).getAttributeInt(
                ExifInterface.TAG_ORIENTATION,
                ExifInterface.ORIENTATION_NORMAL,
            )
        }.getOrDefault(ExifInterface.ORIENTATION_NORMAL)

        val matrix = Matrix()
        when (orientation) {
            ExifInterface.ORIENTATION_ROTATE_90 -> matrix.postRotate(90f)
            ExifInterface.ORIENTATION_ROTATE_180 -> matrix.postRotate(180f)
            ExifInterface.ORIENTATION_ROTATE_270 -> matrix.postRotate(270f)
            ExifInterface.ORIENTATION_FLIP_HORIZONTAL -> matrix.preScale(-1f, 1f)
            ExifInterface.ORIENTATION_FLIP_VERTICAL -> matrix.preScale(1f, -1f)
            else -> return rawBmp
        }
        val rotated = Bitmap.createBitmap(rawBmp, 0, 0, rawBmp.width, rawBmp.height, matrix, true)
        if (rotated !== rawBmp) rawBmp.recycle()
        return rotated
    }

    private fun saveJpeg(bitmap: Bitmap, dest: File, maxSide: Int, quality: Int) {
        val w = bitmap.width
        val h = bitmap.height
        val longest = max(w, h)
        val scaled = if (longest > maxSide) {
            val ratio = maxSide.toFloat() / longest.toFloat()
            Bitmap.createScaledBitmap(
                bitmap,
                (w * ratio).roundToInt().coerceAtLeast(1),
                (h * ratio).roundToInt().coerceAtLeast(1),
                true,
            )
        } else {
            bitmap
        }
        try {
            FileOutputStream(dest).use { out ->
                scaled.compress(Bitmap.CompressFormat.JPEG, quality, out)
            }
        } finally {
            if (scaled !== bitmap) scaled.recycle()
        }
    }
}
