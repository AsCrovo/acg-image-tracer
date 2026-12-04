package com.ascrovo.acgtracer.data

import android.content.ContentValues
import android.content.Context
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import java.security.MessageDigest

data class TraceHistoryEntry(
    val id: Long = 0L,
    val imageKey: String,
    val displayName: String,
    val thumbPath: String = "",
    val artist: String = "",
    val platform: String = "",
    val sourceUrl: String = "",
    val title: String = "",
    val sourceMethod: String = "",
    val similarity: Int = 0,
    val createdAtMs: Long = 0L,
    val starred: Boolean = false,
    val pid: String = "",
    val authorId: String = "",
    val originalSourceUrl: String = "",
    val originalPlatform: String = "",
) {
    val preferredOpenUrl: String
        get() = originalSourceUrl.ifBlank { sourceUrl }

    val booruPostUrl: String
        get() = sourceUrl.takeIf { originalSourceUrl.isNotBlank() && it != originalSourceUrl }.orEmpty()
}

data class FavoriteArtistEntry(
    val id: Long = 0L,
    val artistKey: String,
    val artistName: String,
    val platform: String = "",
    val profileUrl: String = "",
    val note: String = "",
    val createdAtMs: Long = 0L,
)

/**
 * Pure JVM helper logic for history eviction, filtering, and artist key normalization.
 */
object TraceHistoryLogic {

    const val DEFAULT_MAX_UNSTARRED = 300

    fun normalizeArtistKey(artistName: String): String {
        return artistName.trim().replace(Regex("""\s+"""), " ").lowercase()
    }

    fun buildImageKey(displayName: String, stableSeed: String): String {
        val raw = "${displayName.trim()}|${stableSeed.trim()}"
        val digest = MessageDigest.getInstance("SHA-256").digest(raw.toByteArray(Charsets.UTF_8))
        return digest.take(12).joinToString("") { "%02x".format(it) }
    }

    fun computeEvictableHistoryIds(
        entries: List<TraceHistoryEntry>,
        maxUnstarred: Int = DEFAULT_MAX_UNSTARRED,
    ): List<Long> {
        if (maxUnstarred < 0) return emptyList()
        val unstarredNewestFirst = entries
            .filter { !it.starred }
            .sortedByDescending { it.createdAtMs }
        if (unstarredNewestFirst.size <= maxUnstarred) return emptyList()
        return unstarredNewestFirst.drop(maxUnstarred).map { it.id }
    }

    fun filterHistoryEntries(
        entries: List<TraceHistoryEntry>,
        query: String = "",
        starredOnly: Boolean = false,
    ): List<TraceHistoryEntry> {
        val q = query.trim().lowercase()
        return entries.filter { entry ->
            if (starredOnly && !entry.starred) return@filter false
            if (q.isEmpty()) return@filter true
            entry.displayName.lowercase().contains(q) ||
                entry.artist.lowercase().contains(q) ||
                entry.platform.lowercase().contains(q) ||
                entry.title.lowercase().contains(q) ||
                entry.sourceUrl.lowercase().contains(q) ||
                entry.pid.lowercase().contains(q) ||
                entry.authorId.lowercase().contains(q) ||
                entry.originalSourceUrl.lowercase().contains(q) ||
                entry.originalPlatform.lowercase().contains(q)
        }
    }

    fun guessArtistProfileUrl(
        artistName: String,
        platform: String,
        sourceUrl: String = "",
        authorId: String = "",
    ): String {
        val cleanArtist = artistName.trim()
        val cleanAuthorId = authorId.trim()
        val lowerPlatform = platform.trim().lowercase()
        if (sourceUrl.startsWith("http", ignoreCase = true) &&
            (sourceUrl.contains("/users/", ignoreCase = true) ||
                sourceUrl.contains("tags=", ignoreCase = true))
        ) {
            return sourceUrl
        }
        return when {
            lowerPlatform.contains("pixiv") && cleanAuthorId.isNotEmpty() && cleanAuthorId.all { it.isDigit() } ->
                "https://www.pixiv.net/users/$cleanAuthorId"
            lowerPlatform.contains("pixiv") && cleanArtist.isNotEmpty() ->
                "https://www.pixiv.net/search_user.php?s_mode=s_usr&nick=${encodeQueryComponent(cleanArtist)}"
            (lowerPlatform.contains("twitter") || lowerPlatform == "x" || lowerPlatform.contains("x/")) &&
                cleanAuthorId.isNotEmpty() ->
                "https://x.com/${cleanAuthorId.removePrefix("@")}"
            lowerPlatform.contains("danbooru") && cleanArtist.isNotEmpty() ->
                "https://danbooru.donmai.us/posts?tags=${encodeQueryComponent(cleanArtist)}"
            lowerPlatform.contains("safebooru") && cleanArtist.isNotEmpty() ->
                "https://safebooru.donmai.us/posts?tags=${encodeQueryComponent(cleanArtist)}"
            lowerPlatform.contains("yande") && cleanArtist.isNotEmpty() ->
                "https://yande.re/post?tags=${encodeQueryComponent(cleanArtist)}"
            lowerPlatform.contains("konachan") && cleanArtist.isNotEmpty() ->
                "https://konachan.com/post?tags=${encodeQueryComponent(cleanArtist)}"
            lowerPlatform.contains("gelbooru") && cleanArtist.isNotEmpty() ->
                "https://gelbooru.com/index.php?page=post&s=list&tags=${encodeQueryComponent(cleanArtist)}"
            sourceUrl.startsWith("http", ignoreCase = true) -> sourceUrl
            cleanArtist.isNotEmpty() ->
                "https://www.pixiv.net/search_user.php?s_mode=s_usr&nick=${encodeQueryComponent(cleanArtist)}"
            else -> ""
        }
    }

    private fun encodeQueryComponent(value: String): String {
        return java.net.URLEncoder.encode(value, Charsets.UTF_8.name())
    }
}

class TraceHistoryDatabase(
    context: Context,
) : SQLiteOpenHelper(context.applicationContext, DB_NAME, null, DB_VERSION) {

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_HISTORY (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                image_key TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                thumb_path TEXT NOT NULL DEFAULT '',
                artist TEXT NOT NULL DEFAULT '',
                platform TEXT NOT NULL DEFAULT '',
                source_url TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL DEFAULT '',
                source_method TEXT NOT NULL DEFAULT '',
                similarity INTEGER NOT NULL DEFAULT 0,
                created_at_ms INTEGER NOT NULL,
                starred INTEGER NOT NULL DEFAULT 0,
                pid TEXT NOT NULL DEFAULT '',
                author_id TEXT NOT NULL DEFAULT '',
                original_source_url TEXT NOT NULL DEFAULT '',
                original_platform TEXT NOT NULL DEFAULT ''
            )
            """.trimIndent(),
        )
        db.execSQL(
            "CREATE INDEX IF NOT EXISTS idx_history_created ON $TABLE_HISTORY(created_at_ms DESC)",
        )
        db.execSQL(
            """
            CREATE TABLE IF NOT EXISTS $TABLE_FAVORITE_ARTISTS (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                artist_key TEXT NOT NULL UNIQUE,
                artist_name TEXT NOT NULL,
                platform TEXT NOT NULL DEFAULT '',
                profile_url TEXT NOT NULL DEFAULT '',
                note TEXT NOT NULL DEFAULT '',
                created_at_ms INTEGER NOT NULL
            )
            """.trimIndent(),
        )
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) {
        onCreate(db)
        val existingCols = hashSetOf<String>()
        db.rawQuery("PRAGMA table_info($TABLE_HISTORY)", null).use { cursor ->
            val nameIdx = cursor.getColumnIndex("name")
            while (cursor.moveToNext()) {
                if (nameIdx >= 0) existingCols += cursor.getString(nameIdx).orEmpty()
            }
        }
        val extraCols = listOf(
            "pid" to "TEXT NOT NULL DEFAULT ''",
            "author_id" to "TEXT NOT NULL DEFAULT ''",
            "original_source_url" to "TEXT NOT NULL DEFAULT ''",
            "original_platform" to "TEXT NOT NULL DEFAULT ''",
        )
        for ((col, def) in extraCols) {
            if (col !in existingCols) {
                db.execSQL("ALTER TABLE $TABLE_HISTORY ADD COLUMN $col $def")
            }
        }
    }

    fun upsertHistory(
        entry: TraceHistoryEntry,
        maxUnstarred: Int = TraceHistoryLogic.DEFAULT_MAX_UNSTARRED,
    ): List<String> {
        val db = writableDatabase
        val evictedThumbPaths = mutableListOf<String>()
        db.beginTransaction()
        try {
            var existingStarred = false
            var existingThumbPath = ""
            var existingArtist = ""
            var existingPlatform = ""
            var existingSourceUrl = ""
            var existingTitle = ""
            var existingSimilarity = 0
            var existingPid = ""
            var existingAuthorId = ""
            var existingOriginalSourceUrl = ""
            var existingOriginalPlatform = ""

            db.query(
                TABLE_HISTORY,
                arrayOf(
                    "starred",
                    "thumb_path",
                    "artist",
                    "platform",
                    "source_url",
                    "title",
                    "similarity",
                    "pid",
                    "author_id",
                    "original_source_url",
                    "original_platform",
                ),
                "image_key = ?",
                arrayOf(entry.imageKey),
                null,
                null,
                null,
            ).use { cursor ->
                if (cursor.moveToFirst()) {
                    existingStarred = cursor.getInt(0) != 0
                    existingThumbPath = cursor.getString(1).orEmpty()
                    existingArtist = cursor.getString(2).orEmpty()
                    existingPlatform = cursor.getString(3).orEmpty()
                    existingSourceUrl = cursor.getString(4).orEmpty()
                    existingTitle = cursor.getString(5).orEmpty()
                    existingSimilarity = cursor.getInt(6)
                    existingPid = cursor.getString(7).orEmpty()
                    existingAuthorId = cursor.getString(8).orEmpty()
                    existingOriginalSourceUrl = cursor.getString(9).orEmpty()
                    existingOriginalPlatform = cursor.getString(10).orEmpty()
                }
            }

            val isDifferentSource = entry.sourceUrl.isNotBlank() &&
                existingSourceUrl.isNotBlank() &&
                entry.sourceUrl != existingSourceUrl
            val resolvedArtist = if (isDifferentSource) entry.artist else entry.artist.ifBlank { existingArtist }
            val resolvedPlatform = if (isDifferentSource) entry.platform else entry.platform.ifBlank { existingPlatform }
            val resolvedSourceUrl = entry.sourceUrl.ifBlank { existingSourceUrl }
            val resolvedTitle = if (isDifferentSource) entry.title else entry.title.ifBlank { existingTitle }
            val resolvedSimilarity = if (isDifferentSource) {
                entry.similarity
            } else {
                maxOf(entry.similarity, existingSimilarity)
            }
            val resolvedPid = if (isDifferentSource) entry.pid else entry.pid.ifBlank { existingPid }
            val resolvedAuthorId = if (isDifferentSource) entry.authorId else entry.authorId.ifBlank { existingAuthorId }
            val resolvedOriginalSourceUrl = if (isDifferentSource) {
                entry.originalSourceUrl
            } else {
                entry.originalSourceUrl.ifBlank { existingOriginalSourceUrl }
            }
            val resolvedOriginalPlatform = if (isDifferentSource) {
                entry.originalPlatform
            } else {
                entry.originalPlatform.ifBlank { existingOriginalPlatform }
            }

            val values = ContentValues().apply {
                put("image_key", entry.imageKey)
                put("display_name", entry.displayName)
                put("thumb_path", entry.thumbPath.ifBlank { existingThumbPath })
                put("artist", resolvedArtist)
                put("platform", resolvedPlatform)
                put("source_url", resolvedSourceUrl)
                put("title", resolvedTitle)
                put("source_method", entry.sourceMethod)
                put("similarity", resolvedSimilarity)
                put("created_at_ms", if (entry.createdAtMs > 0L) entry.createdAtMs else System.currentTimeMillis())
                put("starred", if (existingStarred || entry.starred) 1 else 0)
                put("pid", resolvedPid)
                put("author_id", resolvedAuthorId)
                put("original_source_url", resolvedOriginalSourceUrl)
                put("original_platform", resolvedOriginalPlatform)
            }

            db.insertWithOnConflict(TABLE_HISTORY, null, values, SQLiteDatabase.CONFLICT_REPLACE)

            val allEntries = readAllHistoryLocked(db)
            val evictIds = TraceHistoryLogic.computeEvictableHistoryIds(allEntries, maxUnstarred)
            if (evictIds.isNotEmpty()) {
                val evictSet = evictIds.toHashSet()
                val keptThumbs = allEntries
                    .filter { it.id !in evictSet }
                    .map { it.thumbPath }
                    .filter { it.isNotBlank() }
                    .toHashSet()
                allEntries
                    .filter { it.id in evictSet && it.thumbPath.isNotBlank() && it.thumbPath !in keptThumbs }
                    .forEach { evictedThumbPaths += it.thumbPath }
                val placeholders = evictIds.joinToString(",") { "?" }
                db.delete(
                    TABLE_HISTORY,
                    "id IN ($placeholders)",
                    evictIds.map { it.toString() }.toTypedArray(),
                )
            }

            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return evictedThumbPaths
    }

    fun listHistory(): List<TraceHistoryEntry> {
        return readAllHistoryLocked(readableDatabase)
    }

    fun toggleHistoryStar(id: Long): Boolean? {
        val db = writableDatabase
        var nextStarred: Boolean? = null
        db.beginTransaction()
        try {
            db.query(
                TABLE_HISTORY,
                arrayOf("starred"),
                "id = ?",
                arrayOf(id.toString()),
                null,
                null,
                null,
            ).use { cursor ->
                if (cursor.moveToFirst()) {
                    nextStarred = cursor.getInt(0) == 0
                }
            }
            val starredVal = nextStarred
            if (starredVal != null) {
                val values = ContentValues().apply {
                    put("starred", if (starredVal) 1 else 0)
                }
                db.update(TABLE_HISTORY, values, "id = ?", arrayOf(id.toString()))
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return nextStarred
    }

    fun deleteHistory(id: Long): String? {
        val db = writableDatabase
        var thumbToDelete: String? = null
        db.beginTransaction()
        try {
            var removedThumb = ""
            db.query(
                TABLE_HISTORY,
                arrayOf("thumb_path"),
                "id = ?",
                arrayOf(id.toString()),
                null,
                null,
                null,
            ).use { cursor ->
                if (cursor.moveToFirst()) {
                    removedThumb = cursor.getString(0).orEmpty()
                }
            }
            db.delete(TABLE_HISTORY, "id = ?", arrayOf(id.toString()))
            if (removedThumb.isNotBlank()) {
                db.query(
                    TABLE_HISTORY,
                    arrayOf("COUNT(*)"),
                    "thumb_path = ?",
                    arrayOf(removedThumb),
                    null,
                    null,
                    null,
                ).use { cursor ->
                    val count = if (cursor.moveToFirst()) cursor.getInt(0) else 0
                    if (count == 0) {
                        thumbToDelete = removedThumb
                    }
                }
            }
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return thumbToDelete
    }

    fun clearUnstarredHistory(): List<String> {
        val db = writableDatabase
        val pathsToDelete = mutableListOf<String>()
        db.beginTransaction()
        try {
            val all = readAllHistoryLocked(db)
            val keptThumbs = all.filter { it.starred }.map { it.thumbPath }.toHashSet()
            all.filter { !it.starred && it.thumbPath.isNotBlank() && it.thumbPath !in keptThumbs }
                .forEach { pathsToDelete += it.thumbPath }
            db.delete(TABLE_HISTORY, "starred = 0", null)
            db.setTransactionSuccessful()
        } finally {
            db.endTransaction()
        }
        return pathsToDelete
    }

    fun upsertFavoriteArtist(
        artistName: String,
        platform: String,
        profileUrl: String,
        note: String = "",
    ) {
        val trimmedName = artistName.trim()
        if (trimmedName.isEmpty()) return
        val key = TraceHistoryLogic.normalizeArtistKey(trimmedName)
        val resolvedUrl = profileUrl.ifBlank {
            TraceHistoryLogic.guessArtistProfileUrl(trimmedName, platform, "")
        }
        val values = ContentValues().apply {
            put("artist_key", key)
            put("artist_name", trimmedName)
            put("platform", platform.trim())
            put("profile_url", resolvedUrl)
            put("note", note.trim())
            put("created_at_ms", System.currentTimeMillis())
        }
        writableDatabase.insertWithOnConflict(
            TABLE_FAVORITE_ARTISTS,
            null,
            values,
            SQLiteDatabase.CONFLICT_REPLACE,
        )
    }

    fun removeFavoriteArtistByKey(artistKey: String) {
        val key = TraceHistoryLogic.normalizeArtistKey(artistKey)
        writableDatabase.delete(TABLE_FAVORITE_ARTISTS, "artist_key = ?", arrayOf(key))
    }

    fun removeFavoriteArtistById(id: Long) {
        writableDatabase.delete(TABLE_FAVORITE_ARTISTS, "id = ?", arrayOf(id.toString()))
    }

    fun listFavoriteArtists(): List<FavoriteArtistEntry> {
        val result = mutableListOf<FavoriteArtistEntry>()
        readableDatabase.query(
            TABLE_FAVORITE_ARTISTS,
            arrayOf("id", "artist_key", "artist_name", "platform", "profile_url", "note", "created_at_ms"),
            null,
            null,
            null,
            null,
            "created_at_ms DESC",
        ).use { cursor ->
            while (cursor.moveToNext()) {
                result += FavoriteArtistEntry(
                    id = cursor.getLong(0),
                    artistKey = cursor.getString(1).orEmpty(),
                    artistName = cursor.getString(2).orEmpty(),
                    platform = cursor.getString(3).orEmpty(),
                    profileUrl = cursor.getString(4).orEmpty(),
                    note = cursor.getString(5).orEmpty(),
                    createdAtMs = cursor.getLong(6),
                )
            }
        }
        return result
    }

    private fun readAllHistoryLocked(db: SQLiteDatabase): List<TraceHistoryEntry> {
        val result = mutableListOf<TraceHistoryEntry>()
        db.query(
            TABLE_HISTORY,
            arrayOf(
                "id",
                "image_key",
                "display_name",
                "thumb_path",
                "artist",
                "platform",
                "source_url",
                "title",
                "source_method",
                "similarity",
                "created_at_ms",
                "starred",
                "pid",
                "author_id",
                "original_source_url",
                "original_platform",
            ),
            null,
            null,
            null,
            null,
            "starred DESC, created_at_ms DESC",
        ).use { cursor ->
            while (cursor.moveToNext()) {
                result += TraceHistoryEntry(
                    id = cursor.getLong(0),
                    imageKey = cursor.getString(1).orEmpty(),
                    displayName = cursor.getString(2).orEmpty(),
                    thumbPath = cursor.getString(3).orEmpty(),
                    artist = cursor.getString(4).orEmpty(),
                    platform = cursor.getString(5).orEmpty(),
                    sourceUrl = cursor.getString(6).orEmpty(),
                    title = cursor.getString(7).orEmpty(),
                    sourceMethod = cursor.getString(8).orEmpty(),
                    similarity = cursor.getInt(9),
                    createdAtMs = cursor.getLong(10),
                    starred = cursor.getInt(11) != 0,
                    pid = cursor.getString(12).orEmpty(),
                    authorId = cursor.getString(13).orEmpty(),
                    originalSourceUrl = cursor.getString(14).orEmpty(),
                    originalPlatform = cursor.getString(15).orEmpty(),
                )
            }
        }
        return result
    }

    companion object {
        const val DB_NAME = "acg_tracer_history.db"
        const val DB_VERSION = 2
        private const val TABLE_HISTORY = "trace_history"
        private const val TABLE_FAVORITE_ARTISTS = "favorite_artists"
    }
}
