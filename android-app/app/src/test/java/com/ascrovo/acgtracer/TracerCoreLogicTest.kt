package com.ascrovo.acgtracer

import com.ascrovo.acgtracer.data.DefaultSearchSites
import com.ascrovo.acgtracer.data.RelaySafetyPolicy
import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.UploadStrategy
import com.ascrovo.acgtracer.network.FilenameMetadataEnricher
import com.ascrovo.acgtracer.ui.webview.WebViewUploadScripts
import com.ascrovo.acgtracer.util.FilenameSourceParser
import com.ascrovo.acgtracer.util.ShareImageIngestor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TracerCoreLogicTest {

    @Test
    fun builtInSitesContain7EnabledDefaultsAndNewRecommendations() {
        val sites = DefaultSearchSites.builtInSites()
        val enabledIds = sites.filter { it.enabled }.map { it.id }.toSet()
        assertEquals(7, enabledIds.size)
        assertTrue("saucenao" in enabledIds)
        assertTrue("ascii2d" in enabledIds)
        assertTrue("google_lens" in enabledIds)
        assertTrue("yandex" in enabledIds)
        assertTrue("tracemoe" in enabledIds)
        assertTrue("soutubot" in enabledIds)
        assertTrue("animetrace" in enabledIds)

        val saucenao = sites.first { it.id == "saucenao" }
        assertEquals(UploadStrategy.DIRECT_MULTIPART_POST, saucenao.uploadStrategy)
        assertEquals("https://saucenao.com/search.php", saucenao.postActionUrl)
        assertEquals("file", saucenao.fileFieldName)
    }

    @Test
    fun mergeWithBuiltInsPreservesCustomSitesAndOrder() {
        val custom = SearchSiteConfig(
            id = "custom_1",
            name = "MyCustom",
            url = "https://example.com/search",
            enabled = true,
            order = 0,
            isBuiltIn = false,
        )
        val staleGoogle = SearchSiteConfig(
            id = "google_lens",
            name = "Google识图",
            url = "https://www.google.com/imghp?hl=zh-CN",
            enabled = false,
            order = 5,
            isBuiltIn = true,
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
        )
        val merged = DefaultSearchSites.mergeWithBuiltIns(listOf(custom, staleGoogle))
        assertEquals("custom_1", merged.first().id)
        assertEquals(11, merged.size)
        val upgradedGoogle = merged.first { it.id == "google_lens" }
        assertFalse(upgradedGoogle.enabled)
        assertEquals(5, upgradedGoogle.order)
        assertEquals(UploadStrategy.DIRECT_MULTIPART_POST, upgradedGoogle.uploadStrategy)
        assertEquals("https://lens.google.com/v3/upload?hl=zh-CN", upgradedGoogle.postActionUrl)
        assertEquals("encoded_image", upgradedGoogle.fileFieldName)
    }

    @Test
    fun buildDirectMultipartBootstrapHtmlContainsFormActionAndField() {
        val google = DefaultSearchSites.builtInSites().first { it.id == "google_lens" }
        val html = WebViewUploadScripts.buildDirectMultipartBootstrapHtml(google, "sample.jpg")
        assertTrue(html.contains("https://lens.google.com/v3/upload?hl=zh-CN"))
        assertTrue(html.contains("encoded_image"))
        assertTrue(html.contains("sample.jpg"))
        assertTrue(html.contains("form.submit()"))
    }

    @Test
    fun relaySafetyPolicyAutoDisablesWhenVpnActive() {
        assertTrue(
            RelaySafetyPolicy.shouldAutoDisableRelay(
                vpnOrProxyActive = true,
                autoDisableOnVpn = true,
                relayCurrentlyEnabled = true,
            ),
        )
        assertFalse(
            RelaySafetyPolicy.shouldAutoDisableRelay(
                vpnOrProxyActive = false,
                autoDisableOnVpn = true,
                relayCurrentlyEnabled = true,
            ),
        )
        assertFalse(
            RelaySafetyPolicy.shouldAutoDisableRelay(
                vpnOrProxyActive = true,
                autoDisableOnVpn = false,
                relayCurrentlyEnabled = true,
            ),
        )
    }

    @Test
    fun buildAutoInjectScriptEncodesSelectorAndFilenameSafely() {
        val site = SearchSiteConfig(
            id = "custom_test",
            name = "TestSite",
            url = "https://example.com/",
            inputSelector = "input[name=\"img\"]",
            uploadStrategy = UploadStrategy.DOM_FILE_INPUT_INJECT,
            autoSubmitForm = true,
        )
        val js = WebViewUploadScripts.buildAutoInjectScript(site, "test_art.jpg")
        assertTrue(js.contains("AcgTracerBridge.getImageBase64()"))
        assertTrue(js.contains("test_art.jpg"))
        assertTrue(js.contains("DataTransfer"))
    }

    @Test
    fun filenameParserRecognizesAcgConventionsAndIgnoresCameraNames() {
        val strictPixiv = FilenameSourceParser.parse("151703767_p0.png")
        assertTrue(strictPixiv.matched)
        assertTrue(strictPixiv.highConfidence)
        assertEquals("Pixiv", strictPixiv.platform)
        assertEquals("151703767", strictPixiv.pid)
        assertEquals(0, strictPixiv.pageIndex)
        assertEquals("https://www.pixiv.net/artworks/151703767", strictPixiv.primaryUrl)

        val masterPixiv = FilenameSourceParser.parse("151703767_p2_master1200.jpg")
        assertTrue(masterPixiv.matched)
        assertEquals("151703767", masterPixiv.pid)
        assertEquals(2, masterPixiv.pageIndex)

        val kwPixiv = FilenameSourceParser.parse("[pixiv]pid_98765432_p1.webp")
        assertTrue(kwPixiv.matched)
        assertEquals("98765432", kwPixiv.pid)

        val embeddedWinPath = FilenameSourceParser.parse("""D:\Downloads\Gallery\artist_151703767_p0.png""")
        assertTrue(embeddedWinPath.matched)
        assertEquals("151703767", embeddedWinPath.pid)
        assertEquals(0, embeddedWinPath.pageIndex)

        val drawnByMd5 = FilenameSourceParser.parse("blue_archive__drawn_by_ask_(askzy)__0123456789abcdef0123456789abcdef.png")
        assertTrue(drawnByMd5.matched)
        assertTrue(drawnByMd5.highConfidence)
        assertEquals("Danbooru", drawnByMd5.platform)
        assertEquals("ask_(askzy)", drawnByMd5.artist)
        assertEquals("0123456789abcdef0123456789abcdef", drawnByMd5.md5)
        assertTrue(drawnByMd5.tags.contains("blue_archive"))

        val yandereWithExt = FilenameSourceParser.parse("yande.re 1122334 swimsuit thighhighs.jpg")
        assertTrue(yandereWithExt.matched)
        assertEquals("Yande.re", yandereWithExt.platform)
        assertEquals("1122334", yandereWithExt.pid)
        assertEquals("https://yande.re/post/show/1122334", yandereWithExt.primaryUrl)

        val yandereNoExt = FilenameSourceParser.parse("yande.re 1122334")
        assertTrue(yandereNoExt.matched)
        assertEquals("1122334", yandereNoExt.pid)

        val konachan = FilenameSourceParser.parse("Konachan.com - 345678 sample.png")
        assertTrue(konachan.matched)
        assertEquals("Konachan", konachan.platform)
        assertEquals("345678", konachan.pid)

        val danbooru = FilenameSourceParser.parse("danbooru_7654321.jpg")
        assertTrue(danbooru.matched)
        assertEquals("Danbooru", danbooru.platform)
        assertEquals("https://danbooru.donmai.us/posts/7654321", danbooru.primaryUrl)

        val twitter = FilenameSourceParser.parse("twitter_mika_pikazo_1890123456789012345_1.jpg")
        assertTrue(twitter.matched)
        assertEquals("X/Twitter", twitter.platform)
        assertEquals("@mika_pikazo", twitter.artist)
        assertEquals("https://x.com/mika_pikazo/status/1890123456789012345", twitter.primaryUrl)

        val md5Only = FilenameSourceParser.parse("0123456789abcdef0123456789abcdef.jpg")
        assertTrue(md5Only.matched)
        assertFalse(md5Only.highConfidence)
        assertEquals("MD5", md5Only.platform)

        assertFalse(FilenameSourceParser.parse("IMG_20261202_123456.jpg").matched)
        assertFalse(FilenameSourceParser.parse("mmexport1733100000000.jpg").matched)
    }

    @Test
    fun metadataEnricherParsesDanbooruAndPixivResponses() {
        val md5Clue = FilenameSourceParser.parse("0123456789abcdef0123456789abcdef.png")
        val danbooruJson = """
            [{
              "id": 778899,
              "pixiv_id": 151703767,
              "tag_string_artist": "wlop",
              "tag_string_character": "yan_qing",
              "tag_string_copyright": "ghostblade",
              "source": ""
            }]
        """.trimIndent()
        val enrichedMd5 = FilenameMetadataEnricher.applyDanbooruPostJson(md5Clue, danbooruJson, isMd5Lookup = true)
        assertNotNull(enrichedMd5)
        assertTrue(enrichedMd5!!.highConfidence)
        assertTrue(enrichedMd5.enriched)
        assertEquals("Danbooru", enrichedMd5.platform)
        assertEquals("wlop", enrichedMd5.artist)
        assertEquals("yan_qing", enrichedMd5.character)
        assertEquals("ghostblade", enrichedMd5.work)
        assertEquals("https://www.pixiv.net/artworks/151703767", enrichedMd5.sourceUrl)
        assertEquals("https://danbooru.donmai.us/posts/778899", enrichedMd5.postUrl)

        val pixivClue = FilenameSourceParser.parse("151703767_p0.png")
        val ajaxJson = """
            {"error": false, "body": {"userName": "MikaPikazo", "illustTitle": "Neon Star"}}
        """.trimIndent()
        val enrichedPixiv = FilenameMetadataEnricher.applyPixivAjaxJson(pixivClue, ajaxJson)
        assertNotNull(enrichedPixiv)
        assertEquals("MikaPikazo", enrichedPixiv!!.artist)
        assertEquals("Neon Star", enrichedPixiv.title)
        assertTrue(enrichedPixiv.enriched)
    }

    @Test
    fun extractFileNameFromPathHandlesDocumentIdsAndPaths() {
        assertEquals(
            "151703767_p0.png",
            ShareImageIngestor.extractFileNameFromPath("primary:Download/Pixiv/151703767_p0.png?size=full"),
        )
        assertEquals(
            "drawn_by_ask.jpg",
            ShareImageIngestor.extractFileNameFromPath("""E:\Images\drawn_by_ask.jpg#frag"""),
        )
        assertEquals(
            "clean.png",
            ShareImageIngestor.extractFileNameFromPath("/storage/emulated/0/Pictures/clean.png\r\n"),
        )
    }
}
