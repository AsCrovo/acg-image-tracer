package com.ascrovo.acgtracer.data

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import androidx.exifinterface.media.ExifInterface
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import kotlin.math.max
import kotlin.math.roundToInt

class TraceHistoryRepository(
    context: Context,
) {
    private val appContext = context.applicationContext
    private val db = TraceHistoryDatabase(appContext)
    private val thumbsDir = File(appContext.filesDir, "history_thumbs").apply { mkdirs() }
    private val dbMutex = Mutex()
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val _historyFlow = MutableStateFlow<List<TraceHistoryEntry>>(emptyList())
    val historyFlow: StateFlow<List<TraceHistoryEntry>> = _historyFlow.asStateFlow()

    private val _favoriteArtistsFlow = MutableStateFlow<List<FavoriteArtistEntry>>(emptyList())
    val favoriteArtistsFlow: StateFlow<List<FavoriteArtistEntry>> = _favoriteArtistsFlow.asStateFlow()

    init {
        scope.launch {
            reloadAll()
        }
    }

    suspend fun reloadAll() {
        dbMutex.withLock {
            _historyFlow.value = db.listHistory()
            _favoriteArtistsFlow.value = db.listFavoriteArtists()
        }
    }

    suspend fun recordTrace(
        displayName: String,
        imageFile: File? = null,
        artist: String = "",
        platform: String = "",
        sourceUrl: String = "",
        title: String = "",
        sourceMethod: String = "",
        similarity: Int = 0,
        starred: Boolean = false,
        stableSeed: String = "",
        pid: String = "",
        authorId: String = "",
        originalSourceUrl: String = "",
        originalPlatform: String = "",
    ) = withContext(Dispatchers.IO) {
        val seed = stableSeed.ifBlank {
            "${imageFile?.name.orEmpty()}_${imageFile?.length() ?: 0L}_${sourceUrl}"
        }
        val imageKey = TraceHistoryLogic.buildImageKey(displayName, seed)
        val thumbPath = createOrReuseThumbnail(imageKey = imageKey, imageFile = imageFile)
        val evictedPaths = dbMutex.withLock {
            val evicted = db.upsertHistory(
                TraceHistoryEntry(
                    imageKey = imageKey,
                    displayName = displayName,
                    thumbPath = thumbPath,
                    artist = artist.trim(),
                    platform = platform.trim(),
                    sourceUrl = sourceUrl.trim(),
                    title = title.trim(),
                    sourceMethod = sourceMethod,
                    similarity = similarity,
                    createdAtMs = System.currentTimeMillis(),
                    starred = starred,
                    pid = pid.trim(),
                    authorId = authorId.trim(),
                    originalSourceUrl = originalSourceUrl.trim(),
                    originalPlatform = originalPlatform.trim(),
                ),
            )
            _historyFlow.value = db.listHistory()
            evicted
        }
        evictedPaths.forEach { path ->
            runCatching { File(path).delete() }
        }
    }

    suspend fun toggleHistoryStar(id: Long): Boolean? = withContext(Dispatchers.IO) {
        dbMutex.withLock {
            val toggled = db.toggleHistoryStar(id)
            _historyFlow.value = db.listHistory()
            toggled
        }
    }

    suspend fun deleteHistory(id: Long) = withContext(Dispatchers.IO) {
        val thumbToDelete = dbMutex.withLock {
            val path = db.deleteHistory(id)
            _historyFlow.value = db.listHistory()
            path
        }
        if (!thumbToDelete.isNullOrBlank()) {
            runCatching { File(thumbToDelete).delete() }
        }
    }

    suspend fun clearUnstarredHistory() = withContext(Dispatchers.IO) {
        val deletedThumbs = dbMutex.withLock {
            val paths = db.clearUnstarredHistory()
            _historyFlow.value = db.listHistory()
            paths
        }
        deletedThumbs.forEach { path ->
            runCatching { File(path).delete() }
        }
    }

    suspend fun saveFavoriteArtist(
        artistName: String,
        platform: String,
        profileUrl: String = "",
        note: String = "",
    ) = withContext(Dispatchers.IO) {
        dbMutex.withLock {
            db.upsertFavoriteArtist(
                artistName = artistName,
                platform = platform,
                profileUrl = profileUrl,
                note = note,
            )
            _favoriteArtistsFlow.value = db.listFavoriteArtists()
        }
    }

    suspend fun toggleFavoriteArtist(
        artistName: String,
        platform: String,
        profileUrl: String = "",
    ): Boolean = withContext(Dispatchers.IO) {
        val key = TraceHistoryLogic.normalizeArtistKey(artistName)
        if (key.isEmpty()) return@withContext false
        dbMutex.withLock {
            val currentlyFav = _favoriteArtistsFlow.value.any { it.artistKey == key }
            if (currentlyFav) {
                db.removeFavoriteArtistByKey(key)
            } else {
                db.upsertFavoriteArtist(
                    artistName = artistName,
                    platform = platform,
                    profileUrl = profileUrl,
                )
            }
            _favoriteArtistsFlow.value = db.listFavoriteArtists()
            !currentlyFav
        }
    }

    suspend fun removeFavoriteArtist(id: Long) = withContext(Dispatchers.IO) {
        dbMutex.withLock {
            db.removeFavoriteArtistById(id)
            _favoriteArtistsFlow.value = db.listFavoriteArtists()
        }
    }

    fun isArtistFavorited(artistName: String): Boolean {
        val key = TraceHistoryLogic.normalizeArtistKey(artistName)
        if (key.isEmpty()) return false
        return _favoriteArtistsFlow.value.any { it.artistKey == key }
    }

    private fun createOrReuseThumbnail(imageKey: String, imageFile: File?): String {
        if (imageFile == null || !imageFile.exists()) return ""
        thumbsDir.mkdirs()
        val target = File(thumbsDir, "$imageKey.jpg")
        if (target.exists() && target.length() > 0L) {
            return target.absolutePath
        }

        return runCatching {
            val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
            BitmapFactory.decodeFile(imageFile.absolutePath, bounds)
            val srcW = bounds.outWidth
            val srcH = bounds.outHeight
            if (srcW <= 0 || srcH <= 0) return ""

            var sampleSize = 1
            while (max(srcW / sampleSize, srcH / sampleSize) > MAX_THUMB_PX * 2) {
                sampleSize *= 2
            }

            val decodeOpts = BitmapFactory.Options().apply {
                inSampleSize = sampleSize
                inPreferredConfig = Bitmap.Config.RGB_565
            }
            val sampled = BitmapFactory.decodeFile(imageFile.absolutePath, decodeOpts) ?: return ""
            val orientation = runCatching {
                ExifInterface(imageFile.absolutePath).getAttributeInt(
                    ExifInterface.TAG_ORIENTATION,
                    ExifInterface.ORIENTATION_NORMAL,
                )
            }.getOrDefault(ExifInterface.ORIENTATION_NORMAL)
            val oriented = when (orientation) {
                ExifInterface.ORIENTATION_ROTATE_90 -> Bitmap.createBitmap(
                    sampled, 0, 0, sampled.width, sampled.height, Matrix().apply { postRotate(90f) }, true,
                ).also { if (it !== sampled) sampled.recycle() }
                ExifInterface.ORIENTATION_ROTATE_180 -> Bitmap.createBitmap(
                    sampled, 0, 0, sampled.width, sampled.height, Matrix().apply { postRotate(180f) }, true,
                ).also { if (it !== sampled) sampled.recycle() }
                ExifInterface.ORIENTATION_ROTATE_270 -> Bitmap.createBitmap(
                    sampled, 0, 0, sampled.width, sampled.height, Matrix().apply { postRotate(270f) }, true,
                ).also { if (it !== sampled) sampled.recycle() }
                else -> sampled
            }
            val maxSide = max(oriented.width, oriented.height)
            val scaled = if (maxSide > MAX_THUMB_PX) {
                val scale = MAX_THUMB_PX.toFloat() / maxSide.toFloat()
                val dstW = (oriented.width * scale).roundToInt().coerceAtLeast(1)
                val dstH = (oriented.height * scale).roundToInt().coerceAtLeast(1)
                Bitmap.createScaledBitmap(oriented, dstW, dstH, true).also {
                    if (it !== oriented) oriented.recycle()
                }
            } else {
                oriented
            }

            try {
                FileOutputStream(target).use { out ->
                    scaled.compress(Bitmap.CompressFormat.JPEG, 82, out)
                }
            } finally {
                scaled.recycle()
            }
            target.absolutePath
        }.getOrElse { "" }
    }

    companion object {
        private const val MAX_THUMB_PX = 360
    }
}
