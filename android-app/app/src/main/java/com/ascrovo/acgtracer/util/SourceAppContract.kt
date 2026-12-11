package com.ascrovo.acgtracer.util

/**
 * The wire contract with the *PhotoSweep* gallery organiser (`com.photosweep`).
 *
 * The two apps are independent APKs: no shared module, no shared dependency, no licence crossing
 * the boundary - only a standard `ACTION_SEND` intent with two well-known string extras. This
 * object holds the receiving half of that contract as pure string handling, so the awkward parts
 * (a hostile file name, a stale source marker, an ordinary share that must not change behaviour)
 * are all covered by JVM unit tests instead of an emulator run.
 */
object SourceAppContract {

    /** The only package this app has special handling for. */
    const val PHOTOSWEEP_PACKAGE = "com.photosweep"

    /** Carries the sender's original file name; highest-priority clue for the filename parser. */
    const val EXTRA_ORIGINAL_FILENAME = "com.ascrovo.acgtracer.EXTRA_ORIGINAL_FILENAME"

    /** Names the app that started the trace, so a "back to the organiser" button can be offered. */
    const val EXTRA_SOURCE_APP = "com.ascrovo.acgtracer.EXTRA_SOURCE_APP"

    /** Longest file name worth trusting; anything longer is a broken row, not a real name. */
    private const val MAX_FILENAME_LENGTH = 255

    /**
     * Cleans the sender-supplied file name, or returns `null` when nothing safe survives.
     *
     * The value ends up as a display name and in the tracer's own cache directory, so a name
     * carrying `../` plus a separator could otherwise aim a write outside it. Only the last path
     * segment is kept, traversal markers and control characters are stripped, and a value that is
     * empty afterwards is rejected - the caller then falls back to the `ContentResolver`
     * `DISPLAY_NAME` it already trusts, which keeps ordinary shares byte-for-byte unchanged.
     */
    fun sanitizeOriginalFilename(raw: String?): String? {
        val trimmed = raw?.trim().orEmpty()
        if (trimmed.isEmpty()) return null
        val lastSegment = trimmed
            .substringBefore('?')
            .substringBefore('#')
            .substringAfterLast('/')
            .substringAfterLast('\\')
            .replace(Regex("""[\r\n\t\u0000]+"""), "")
            .replace("..", "")
            .trim()
        if (lastSegment.isEmpty() || lastSegment == ".") return null
        return lastSegment.take(MAX_FILENAME_LENGTH)
    }

    /**
     * Resolves which app started the trace, or `null` for every other entry point.
     *
     * `null` is the common case and has to stay cheap and obvious: a share from the gallery, WeChat
     * or a browser carries no marker and must behave exactly as it did before this feature existed.
     */
    fun resolveSourceApp(rawExtra: String?): String? {
        val value = rawExtra?.trim()?.lowercase(java.util.Locale.ROOT).orEmpty()
        if (value.isEmpty()) return null
        return if (value == PHOTOSWEEP_PACKAGE) PHOTOSWEEP_PACKAGE else null
    }

    /** True when the trace was started by PhotoSweep and the "back" shortcut should be offered. */
    fun isFromPhotoSweep(rawExtra: String?): Boolean =
        resolveSourceApp(rawExtra) == PHOTOSWEEP_PACKAGE

    /**
     * The display name to use for one ingested image.
     *
     * [extraFilename] wins when it is usable, [resolverName] is the existing fallback, and
     * [fallback] is the synthetic name the cache would otherwise get. Keeping this in one pure
     * function is what makes "an ordinary share is unaffected" a test rather than a hope.
     */
    fun pickDisplayName(
        extraFilename: String?,
        resolverName: String?,
        fallback: String
    ): String {
        sanitizeOriginalFilename(extraFilename)?.let { return it }
        val resolved = resolverName?.trim().orEmpty()
        if (resolved.isNotEmpty()) return resolved
        return fallback
    }
}
