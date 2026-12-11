package com.ascrovo.acgtracer

import com.ascrovo.acgtracer.util.FilenameSourceParser
import com.ascrovo.acgtracer.util.SourceAppContract
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Covers the receiving half of the PhotoSweep (com.photosweep) hand-off contract.
 *
 * Two things must hold at the same time, and they pull in opposite directions: an extra-supplied
 * file name has to reach the parser intact so a Pixiv id survives the trip, while a hostile name
 * must never reach the cache directory - and an ordinary share from the gallery, WeChat or a
 * browser must behave exactly as it did before this feature existed.
 */
class SourceAppContractTest {

    // ------------------------------------------------------------ packet identity

    @Test
    fun `contract constants match what the sender writes`() {
        assertEquals("com.ascrovo.acgtracer.EXTRA_ORIGINAL_FILENAME", SourceAppContract.EXTRA_ORIGINAL_FILENAME)
        assertEquals("com.ascrovo.acgtracer.EXTRA_SOURCE_APP", SourceAppContract.EXTRA_SOURCE_APP)
        assertEquals("com.photosweep", SourceAppContract.PHOTOSWEEP_PACKAGE)
    }

    // ---------------------------------------------------------- filename sanitising

    @Test
    fun `a clean acg filename survives untouched`() {
        assertEquals("151703767_p0.png", SourceAppContract.sanitizeOriginalFilename("151703767_p0.png"))
        assertEquals(
            "yande.re 1122334 swimsuit thighhighs.jpg",
            SourceAppContract.sanitizeOriginalFilename("yande.re 1122334 swimsuit thighhighs.jpg"),
        )
        assertEquals(
            "blue_archive__drawn_by_ask_(askzy)__0123456789abcdef0123456789abcdef.png",
            SourceAppContract.sanitizeOriginalFilename(
                "blue_archive__drawn_by_ask_(askzy)__0123456789abcdef0123456789abcdef.png",
            ),
        )
    }

    @Test
    fun `path traversal is stripped so the cache directory stays its own`() {
        assertEquals("passwd.png", SourceAppContract.sanitizeOriginalFilename("../../etc/passwd.png"))
        assertEquals("evil.png", SourceAppContract.sanitizeOriginalFilename("""..\..\windows\evil.png"""))
        assertEquals(
            "151703767_p0.png",
            SourceAppContract.sanitizeOriginalFilename("/storage/emulated/0/Pictures/151703767_p0.png"),
        )
        assertEquals(
            "151703767_p0.png",
            SourceAppContract.sanitizeOriginalFilename("""E:\Gallery\Pixiv\151703767_p0.png"""),
        )
    }

    @Test
    fun `empty and traversal-only values are rejected so the resolver fallback applies`() {
        assertNull(SourceAppContract.sanitizeOriginalFilename(null))
        assertNull(SourceAppContract.sanitizeOriginalFilename(""))
        assertNull(SourceAppContract.sanitizeOriginalFilename("   "))
        assertNull(SourceAppContract.sanitizeOriginalFilename("../../"))
        assertNull(SourceAppContract.sanitizeOriginalFilename(".."))
        assertNull(SourceAppContract.sanitizeOriginalFilename("."))
    }

    @Test
    fun `query strings fragments and control characters are stripped`() {
        assertEquals(
            "151703767_p0.png",
            SourceAppContract.sanitizeOriginalFilename("151703767_p0.png?size=full#frag"),
        )
        assertEquals("clean.png", SourceAppContract.sanitizeOriginalFilename("clean.png\r\n"))
        assertEquals("clean.png", SourceAppContract.sanitizeOriginalFilename("clean\t.png"))
    }

    @Test
    fun `an over-long name is truncated rather than forwarded whole`() {
        val sanitized = SourceAppContract.sanitizeOriginalFilename("a".repeat(400) + ".png")
        assertEquals(255, sanitized?.length)
    }

    // ------------------------------------------------------------- name resolution

    @Test
    fun `the extra filename wins over the resolver name`() {
        // This is the whole point: a FileProvider URI would have reported "share_1234_0.jpg".
        val name = SourceAppContract.pickDisplayName(
            extraFilename = "151703767_p0_master1200.jpg",
            resolverName = "share_1733100000000_0.jpg",
            fallback = "share_1733100000000_0.jpg",
        )
        assertEquals("151703767_p0_master1200.jpg", name)

        val clue = FilenameSourceParser.parse(name)
        assertTrue(clue.matched)
        assertTrue(clue.highConfidence)
        assertEquals("Pixiv", clue.platform)
        assertEquals("151703767", clue.pid)
        assertEquals(0, clue.pageIndex)
    }

    @Test
    fun `an unusable extra falls back to the existing resolver name`() {
        // Every ordinary third-party share lands here, and must be unchanged.
        val name = SourceAppContract.pickDisplayName(
            extraFilename = null,
            resolverName = "mmexport1733100000000.jpg",
            fallback = "share_1_0.jpg",
        )
        assertEquals("mmexport1733100000000.jpg", name)

        val traversal = SourceAppContract.pickDisplayName(
            extraFilename = "../../",
            resolverName = "IMG_20261202_123456.jpg",
            fallback = "share_1_0.jpg",
        )
        assertEquals("IMG_20261202_123456.jpg", traversal)
    }

    @Test
    fun `when neither source names the file the synthetic fallback is used`() {
        val name = SourceAppContract.pickDisplayName(
            extraFilename = "",
            resolverName = "   ",
            fallback = "share_1733100000000_0.jpg",
        )
        assertEquals("share_1733100000000_0.jpg", name)
        // A synthetic name must not produce a false local hit.
        assertFalse(FilenameSourceParser.parse(name).matched)
    }

    @Test
    fun `a preserved name still drives every supported acg convention`() {
        for ((raw, platform) in listOf(
            "151703767_p0.png" to "Pixiv",
            "danbooru_7654321.jpg" to "Danbooru",
            "yande.re 1122334 swimsuit.jpg" to "Yande.re",
            "Konachan.com - 345678 sample.png" to "Konachan",
            "twitter_mika_pikazo_1890123456789012345_1.jpg" to "X/Twitter",
        )) {
            val sanitized = SourceAppContract.sanitizeOriginalFilename(raw)
            assertEquals(raw, sanitized)
            assertEquals(platform, FilenameSourceParser.parse(sanitized!!).platform)
        }
    }

    // ------------------------------------------------------------- source-app state

    @Test
    fun `the photosweep marker is recognised in any casing`() {
        assertTrue(SourceAppContract.isFromPhotoSweep("com.photosweep"))
        assertTrue(SourceAppContract.isFromPhotoSweep("  com.photosweep  "))
        assertTrue(SourceAppContract.isFromPhotoSweep("COM.PHOTOSWEEP"))
        assertEquals(
            "com.photosweep",
            SourceAppContract.resolveSourceApp("com.photosweep"),
        )
    }

    @Test
    fun `every other share leaves the source marker empty`() {
        // Gallery, WeChat, QQ, Twitter, a browser - none of them send this extra, and none of
        // them may end up showing a "back to PhotoSweep" button.
        for (raw in listOf(null, "", "   ", "com.tencent.mm", "com.google.android.apps.photos", "unknown")) {
            assertNull(SourceAppContract.resolveSourceApp(raw))
            assertFalse(SourceAppContract.isFromPhotoSweep(raw))
        }
    }
}
