package com.ascrovo.acgtracer

import com.ascrovo.acgtracer.data.AppThemeMode
import com.ascrovo.acgtracer.data.DefaultSearchSites
import com.ascrovo.acgtracer.data.RelaySafetyPolicy
import com.ascrovo.acgtracer.data.SauceNaoKeySupport
import com.ascrovo.acgtracer.data.SauceNaoSettings
import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.TraceHistoryEntry
import com.ascrovo.acgtracer.data.TraceHistoryLogic
import com.ascrovo.acgtracer.data.UploadStrategy
import com.ascrovo.acgtracer.network.FilenameMetadataEnricher
import com.ascrovo.acgtracer.network.OriginalImageDownloader
import com.ascrovo.acgtracer.network.PixivAccountClient
import com.ascrovo.acgtracer.ui.webview.WebSearchDispatchPolicy
import com.ascrovo.acgtracer.ui.webview.WebViewUploadScripts
import com.ascrovo.acgtracer.util.ExternalAppLauncher
import com.ascrovo.acgtracer.util.FilenameSourceParser
import com.ascrovo.acgtracer.util.ShareImageIngestor
import com.ascrovo.acgtracer.util.SocialFollowLogic
import com.ascrovo.acgtracer.util.SocialPlatform
import com.ascrovo.acgtracer.util.WebExtractedCandidate
import com.ascrovo.acgtracer.util.WebResultExtractor
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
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
        assertEquals(14, merged.size)
        val upgradedGoogle = merged.first { it.id == "google_lens" }
        assertFalse(upgradedGoogle.enabled)
        assertEquals(5, upgradedGoogle.order)
        assertEquals(UploadStrategy.DIRECT_MULTIPART_POST, upgradedGoogle.uploadStrategy)
        assertEquals("https://lens.google.com/v3/upload?hl=zh-CN", upgradedGoogle.postActionUrl)
        assertEquals("encoded_image", upgradedGoogle.fileFieldName)

        listOf("ehentai", "copyseeker", "baidu_image").forEach { extId ->
            val extSite = merged.first { it.id == extId }
            assertFalse(extSite.enabled)
            assertTrue(extSite.lazyOnSelect)
        }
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
    fun sauceNaoKeySupportExposesOfficialGuideAndAttachesKeyToBuiltInSite() {
        assertEquals("https://saucenao.com/user.php", SauceNaoKeySupport.ACCOUNT_URL)
        assertEquals("https://saucenao.com/user.php?page=search-api", SauceNaoKeySupport.API_PAGE_URL)
        assertTrue(SauceNaoKeySupport.guideSteps.size >= 3)
        assertTrue(SauceNaoKeySupport.API_PAGE_URL in SauceNaoKeySupport.guideSteps[1])
        assertTrue(SauceNaoKeySupport.FREE_QUOTA_HINT.contains("30 秒"))
        assertTrue(SauceNaoKeySupport.FREE_QUOTA_HINT.contains("每日"))
        assertTrue(SauceNaoKeySupport.UNCONFIGURED_HINT.contains("API 页面"))

        val sites = DefaultSearchSites.builtInSites()
        val unchanged = SauceNaoKeySupport.applyToSites(sites, "  \n ")
        assertEquals(sites, unchanged)

        val withKey = SauceNaoKeySupport.applyToSites(sites, " key_with_quotes & spaces \n")
        val sauce = withKey.first { it.id == "saucenao" }
        assertEquals("key_with_quotes & spaces", sauce.extraFields["api_key"])
        assertEquals(
            "https://saucenao.com/search.php?api_key=key_with_quotes+%26+spaces",
            sauce.postActionUrl,
        )
        val other = withKey.first { it.id == "ascii2d" }
        assertTrue(other.extraFields.isEmpty())
        assertFalse(other.postActionUrl.contains("api_key"))

        // Re-applying a different key replaces the previous query parameter instead of stacking it.
        val replaced = SauceNaoKeySupport.applyToSites(withKey, "next_key")
        val replacedSauce = replaced.first { it.id == "saucenao" }
        assertEquals("https://saucenao.com/search.php?api_key=next_key", replacedSauce.postActionUrl)
        assertEquals("next_key", replacedSauce.extraFields["api_key"])
        assertFalse(replacedSauce.postActionUrl.contains("key_with_quotes"))

        assertFalse(SauceNaoSettings().isConfigured)
        assertFalse(SauceNaoSettings(" \n ").isConfigured)
        assertTrue(SauceNaoSettings("abc123").isConfigured)
        assertEquals("abc123", SauceNaoKeySupport.normalizeApiKey("abc123\r\n"))
    }

    @Test
    fun directMultipartBootstrapHtmlEmitsSauceNaoApiKeyExtraFields() {
        val sites = SauceNaoKeySupport.applyToSites(DefaultSearchSites.builtInSites(), "demo_key_123")
        val sauce = sites.first { it.id == "saucenao" }
        val html = WebViewUploadScripts.buildDirectMultipartBootstrapHtml(sauce, "sample.jpg")
        assertTrue(html.contains("https://saucenao.com/search.php?api_key=demo_key_123"))
        assertTrue(html.contains("api_key"))
        assertTrue(html.contains("demo_key_123"))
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

    @Test
    fun originalImageDownloaderParsesTargetsAndJsonPayloads() {
        val danbooru = OriginalImageDownloader.parseHdTargetUrl("https://danbooru.donmai.us/posts/7654321")
        assertNotNull(danbooru)
        assertEquals("danbooru", danbooru!!.platform)
        assertEquals("https://danbooru.donmai.us/posts/7654321.json", danbooru.apiUrl)

        val safebooru = OriginalImageDownloader.parseHdTargetUrl("https://safebooru.donmai.us/posts/9988")
        assertNotNull(safebooru)
        assertEquals("safebooru", safebooru!!.platform)

        val yandere = OriginalImageDownloader.parseHdTargetUrl("https://yande.re/post/show/1122334")
        assertNotNull(yandere)
        assertEquals("yandere", yandere!!.platform)

        val konachan = OriginalImageDownloader.parseHdTargetUrl("https://konachan.com/post/show/445566")
        assertNotNull(konachan)
        assertEquals("konachan", konachan!!.platform)

        val gelbooru = OriginalImageDownloader.parseHdTargetUrl("https://gelbooru.com/index.php?page=post&s=view&id=332211")
        assertNotNull(gelbooru)
        assertEquals("gelbooru", gelbooru!!.platform)

        val pixiv = OriginalImageDownloader.parseHdTargetUrl("https://www.pixiv.net/artworks/151703767")
        assertNotNull(pixiv)
        assertEquals("pixiv", pixiv!!.platform)
        assertEquals(0, pixiv.pageIndex)

        val pixivLegacy = OriginalImageDownloader.parseHdTargetUrl(
            "https://www.pixiv.net/member_illust.php?mode=medium&illust_id=151703767",
            pageIndex = 2,
        )
        assertNotNull(pixivLegacy)
        assertEquals("pixiv", pixivLegacy!!.platform)
        assertEquals(2, pixivLegacy.pageIndex)

        val dParsed = OriginalImageDownloader.extractDanbooruFileUrl(
            """{"file_url":"https://cdn.donmai.us/original/demo.png","tag_string_artist":"ask_(askzy)"}""",
        )
        assertEquals("https://cdn.donmai.us/original/demo.png" to "ask_(askzy)", dParsed)

        val mParsed = OriginalImageDownloader.extractMoebooruFileUrl(
            """[{"file_url":"https://files.yande.re/image/demo.jpg","author":"wlop"}]""",
        )
        assertEquals("https://files.yande.re/image/demo.jpg" to "wlop", mParsed)

        val gParsed = OriginalImageDownloader.extractGelbooruFileUrl(
            """{"post":[{"file_url":"https://img3.gelbooru.com/images/demo.png"}]}""",
        )
        assertEquals("https://img3.gelbooru.com/images/demo.png" to "", gParsed)

        val pParsed = OriginalImageDownloader.extractPixivOriginalUrl(
            """{"body":[{"urls":{"original":"https://i.pximg.net/img-original/img/151703767_p0.png"}},{"urls":{"original":"https://i.pximg.net/img-original/img/151703767_p1.png"}}]}""",
            pageIndex = 1,
        )
        assertEquals("https://i.pximg.net/img-original/img/151703767_p1.png", pParsed)
    }

    @Test
    fun traceHistoryLogicEvictsUnstarredAndFiltersAndNormalizes() {
        assertEquals("mika pikazo", TraceHistoryLogic.normalizeArtistKey("  Mika   Pikazo "))

        val entries = listOf(
            TraceHistoryEntry(id = 1L, imageKey = "k1", displayName = "old_unstarred.png", artist = "Alpha", createdAtMs = 100L, starred = false),
            TraceHistoryEntry(id = 2L, imageKey = "k2", displayName = "old_starred.png", artist = "Beta", platform = "Pixiv", createdAtMs = 150L, starred = true),
            TraceHistoryEntry(id = 3L, imageKey = "k3", displayName = "mid_unstarred.png", artist = "Gamma", createdAtMs = 200L, starred = false),
            TraceHistoryEntry(id = 4L, imageKey = "k4", displayName = "new_unstarred.png", artist = "Delta", platform = "Danbooru", createdAtMs = 300L, starred = false),
        )

        val evicted = TraceHistoryLogic.computeEvictableHistoryIds(entries, maxUnstarred = 2)
        assertEquals(listOf(1L), evicted)

        val starredOnly = TraceHistoryLogic.filterHistoryEntries(entries, starredOnly = true)
        assertEquals(listOf(2L), starredOnly.map { it.id })

        val filteredByQuery = TraceHistoryLogic.filterHistoryEntries(entries, query = "danbooru")
        assertEquals(listOf(4L), filteredByQuery.map { it.id })

        val profileUrl = TraceHistoryLogic.guessArtistProfileUrl("ask_(askzy)", "Danbooru")
        assertTrue(profileUrl.contains("danbooru.donmai.us/posts?tags="))
    }

    @Test
    fun webResultExtractorParsesLinksAndSitePayloadsAndRanksCandidates() {
        assertEquals(
            "https://danbooru.donmai.us/posts/123456",
            WebResultExtractor.unwrapRedirectUrl("//danbooru.donmai.us/posts/123456"),
        )
        assertEquals(
            "https://www.pixiv.net/artworks/151703767",
            WebResultExtractor.unwrapRedirectUrl(
                "https://www.google.com/url?q=https%3A%2F%2Fwww.pixiv.net%2Fartworks%2F151703767&sa=U",
            ),
        )

        val pixivLink = WebResultExtractor.parseSourceLink("https://www.pixiv.net/en/artworks/151703767")
        assertNotNull(pixivLink)
        assertTrue(pixivLink!!.isArtworkPage)
        assertEquals("Pixiv", pixivLink.platform)
        assertEquals("151703767", pixivLink.pid)
        assertEquals("https://www.pixiv.net/artworks/151703767", pixivLink.canonicalUrl)

        val pixivLegacy = WebResultExtractor.parseSourceLink(
            "https://www.pixiv.net/member_illust.php?mode=medium&illust_id=987654",
        )
        assertEquals("Pixiv", pixivLegacy?.platform)
        assertEquals("987654", pixivLegacy?.pid)

        val pixivCdn = WebResultExtractor.parseSourceLink(
            "https://i.pximg.net/img-original/img/2026/01/01/00/00/00/151703767_p0.png",
        )
        assertEquals("151703767", pixivCdn?.pid)

        val twitterLink = WebResultExtractor.parseSourceLink("https://twitter.com/mika_pikazo/status/1890123456789012345")
        assertEquals("X/Twitter", twitterLink?.platform)
        assertEquals("@mika_pikazo", twitterLink?.artistHint)
        assertEquals("https://x.com/mika_pikazo/status/1890123456789012345", twitterLink?.canonicalUrl)

        assertEquals("Danbooru", WebResultExtractor.parseSourceLink("https://danbooru.donmai.us/posts/7654321")?.platform)
        assertEquals("Safebooru", WebResultExtractor.parseSourceLink("https://safebooru.donmai.us/posts/9988")?.platform)
        assertEquals("Yande.re", WebResultExtractor.parseSourceLink("https://yande.re/post/show/1122334")?.platform)
        assertEquals("Konachan", WebResultExtractor.parseSourceLink("https://konachan.com/post/show/445566")?.platform)
        assertEquals(
            "Gelbooru",
            WebResultExtractor.parseSourceLink("https://gelbooru.com/index.php?page=post&s=view&id=332211")?.platform,
        )
        assertEquals("E-Hentai", WebResultExtractor.parseSourceLink("https://e-hentai.org/g/12345/abcdef1234/")?.platform)
        assertEquals("Anime", WebResultExtractor.parseSourceLink("https://anilist.co/anime/21519")?.platform)

        assertNull(WebResultExtractor.parseSourceLink("https://saucenao.com/search.php"))
        assertNull(WebResultExtractor.parseSourceLink("https://ascii2d.net/search/color/abc"))
        assertNull(WebResultExtractor.parseSourceLink("https://lens.google.com/search?p=123"))

        val saucenaoLowSim = WebResultExtractor.parseExtractedPayload(
            siteId = "saucenao",
            siteName = "SauceNAO",
            jsonPayload = """{"pageUrl":"https://saucenao.com/search.php","pageTitle":"SauceNAO","candidates":[{"url":"https://www.pixiv.net/artworks/111","artist":"low","similarity":42.5}]}""",
        )
        assertNull(saucenaoLowSim)

        val saucenaoHighSim = WebResultExtractor.parseExtractedPayload(
            siteId = "saucenao",
            siteName = "SauceNAO",
            jsonPayload = """{"pageUrl":"https://saucenao.com/search.php","pageTitle":"SauceNAO","candidates":[{"url":"https://www.pixiv.net/artworks/151703767","artist":"MikaPikazo","title":"Neon","similarity":95.4}]}""",
        )
        assertNotNull(saucenaoHighSim)
        assertEquals("151703767", saucenaoHighSim!!.pid)
        assertEquals(95, saucenaoHighSim.similarity)

        val asciiHit = WebResultExtractor.parseExtractedPayload(
            siteId = "ascii2d",
            siteName = "Ascii2d",
            jsonPayload = """{"pageUrl":"https://ascii2d.net/search/color/x","pageTitle":"Ascii2d","candidates":[{"url":"https://www.pixiv.net/artworks/888888","artist":"ask","title":"Sample"}]}""",
        )
        assertEquals("Pixiv", asciiHit?.platform)
        assertEquals("ask", asciiHit?.artist)

        assertNull(
            WebResultExtractor.parseExtractedPayload(
                siteId = "tracemoe",
                siteName = "Trace.moe",
                jsonPayload = """{"pageUrl":"https://trace.moe/","pageTitle":"trace.moe","candidates":[{"url":"https://anilist.co/anime/1","title":"Weak","similarity":72.0}]}""",
            ),
        )
        val tracemoeHigh = WebResultExtractor.parseExtractedPayload(
            siteId = "tracemoe",
            siteName = "Trace.moe",
            jsonPayload = """{"pageUrl":"https://trace.moe/","pageTitle":"trace.moe","candidates":[{"url":"https://anilist.co/anime/21519","title":"Kimi no Na wa.","similarity":93.4}]}""",
        )
        assertEquals(93, tracemoeHigh?.similarity)
        assertEquals("Anime", tracemoeHigh?.platform)

        val googleHit = WebResultExtractor.parseExtractedPayload(
            siteId = "google_lens",
            siteName = "Google识图",
            jsonPayload = """{"pageUrl":"https://www.google.com/search?tbs=sbi:1","pageTitle":"Google","candidates":[{"url":"https://example.org/blog/1","title":"Blog"},{"url":"https://www.google.com/url?q=https%3A%2F%2Fwww.pixiv.net%2Fartworks%2F151703767","title":"Pixiv Result"}]}""",
        )
        assertNotNull(googleHit)
        assertEquals("Pixiv", googleHit!!.platform)
        assertEquals("151703767", googleHit.pid)

        assertTrue(WebResultExtractor.shouldReplaceWebCandidate(googleHit, saucenaoHighSim))
        assertFalse(WebResultExtractor.shouldReplaceWebCandidate(saucenaoHighSim, googleHit))

        val navConfirmed = WebResultExtractor.parseExtractedPayload(
            siteId = "google_lens",
            siteName = "Google识图",
            jsonPayload = """{"pageUrl":"https://www.pixiv.net/artworks/151703767","pageTitle":"Starry - pixiv","candidates":[]}""",
        )
        assertNotNull(navConfirmed)
        assertTrue(navConfirmed!!.confirmedByNavigation)
        assertEquals("Starry", navConfirmed.title)
        assertTrue(WebResultExtractor.shouldReplaceWebCandidate(saucenaoHighSim, navConfirmed))

        val enrichClue = WebResultExtractor.toFilenameClueForEnrichment(
            WebExtractedCandidate(
                siteId = "google_lens",
                siteName = "Google识图",
                sourceUrl = "https://www.pixiv.net/artworks/151703767",
                platform = "Pixiv",
                pid = "151703767",
                artist = "",
            ),
        )
        assertNotNull(enrichClue)
        assertEquals("Pixiv", enrichClue!!.platform)
        assertEquals("151703767", enrichClue.pid)

        val script = WebViewUploadScripts.buildResultExtractScript("saucenao", "tok1")
        assertTrue(script.contains("AcgTracerBridge.onExtractedResults"))
        assertTrue(script.contains("tok1"))
        assertTrue(script.contains("authorId"))
    }

    @Test
    fun danbooruOriginAndPixivUserIdExtractionWorksAcrossFilenameAndWeb() {
        // 1. Danbooru post pointing to X/Twitter status (including /photo/1 suffix)
        val danbooruXJson = """
            {
              "id": 7654321,
              "pixiv_id": null,
              "tag_string_artist": "ask_(askzy)",
              "tag_string_character": "surtr_(arknights)",
              "tag_string_copyright": "arknights",
              "source": "https://twitter.com/askzy/status/1890123456789012345/photo/1"
            }
        """.trimIndent()
        val danbooruClue = FilenameSourceParser.parse("danbooru_7654321.jpg")
        val enrichedX = FilenameMetadataEnricher.applyDanbooruPostJson(danbooruClue, danbooruXJson, isMd5Lookup = false)
        assertNotNull(enrichedX)
        assertEquals("https://x.com/askzy/status/1890123456789012345", enrichedX!!.originalSourceUrl)
        assertEquals("X/Twitter", enrichedX.originalPlatform)
        assertEquals("1890123456789012345", enrichedX.pid)
        assertEquals("askzy", enrichedX.authorId)
        assertEquals("ask_(askzy)", enrichedX.artist)
        assertEquals("https://x.com/askzy/status/1890123456789012345", enrichedX.primaryUrl)
        assertEquals("https://danbooru.donmai.us/posts/7654321", enrichedX.booruPostUrl)

        // 2. Danbooru post with pixiv_id + i.pximg.net CDN source
        val danbooruPixivJson = """
            {
              "id": 888999,
              "pixiv_id": 151703767,
              "tag_string_artist": "mika_pikazo",
              "tag_string_character": "hakos_baelz",
              "tag_string_copyright": "hololive",
              "source": "https://i.pximg.net/img-original/img/2025/01/01/00/00/00/151703767_p0.png"
            }
        """.trimIndent()
        val parsedPixivOrigin = FilenameMetadataEnricher.parseDanbooruPostJson(danbooruPixivJson)
        assertNotNull(parsedPixivOrigin)
        assertEquals("https://www.pixiv.net/artworks/151703767", parsedPixivOrigin!!.originalSourceUrl)
        assertEquals("Pixiv", parsedPixivOrigin.originalPlatform)
        assertEquals("151703767", parsedPixivOrigin.pid)

        // 3. Pixiv Ajax JSON extracts userId (authorId), userName (artist), and title
        val pixivClue = FilenameSourceParser.parse("151703767_p0.png")
        val ajaxWithUid = """
            {"error": false, "body": {"userId": "1039353", "userName": "MikaPikazo", "illustTitle": "Neon Star"}}
        """.trimIndent()
        val enrichedPixiv = FilenameMetadataEnricher.applyPixivAjaxJson(pixivClue, ajaxWithUid)
        assertNotNull(enrichedPixiv)
        assertEquals("1039353", enrichedPixiv!!.authorId)
        assertEquals("MikaPikazo", enrichedPixiv.artist)
        assertEquals("Neon Star", enrichedPixiv.title)

        // 4. WebResultExtractor extracts authorId from SauceNAO & Ascii2d and triggers Danbooru enrichment even if artist is present
        val sauceWithAuthorUrl = WebResultExtractor.parseExtractedPayload(
            siteId = "saucenao",
            siteName = "SauceNAO",
            jsonPayload = """{"pageUrl":"https://saucenao.com/search.php","pageTitle":"SauceNAO","candidates":[{"url":"https://danbooru.donmai.us/posts/7654321","artist":"ask_(askzy)","authorId":"445566","title":"Demo","similarity":96.0}]}""",
        )
        assertNotNull(sauceWithAuthorUrl)
        assertEquals("445566", sauceWithAuthorUrl!!.authorId)
        val booruEnrichClue = WebResultExtractor.toFilenameClueForEnrichment(sauceWithAuthorUrl)
        assertNotNull(booruEnrichClue)
        assertEquals("Danbooru", booruEnrichClue!!.platform)
        assertEquals("7654321", booruEnrichClue.pid)

        val asciiAuthorUrl = WebResultExtractor.parseExtractedPayload(
            siteId = "ascii2d",
            siteName = "Ascii2d",
            jsonPayload = """{"pageUrl":"https://ascii2d.net/search/color/abc","pageTitle":"Ascii2d","candidates":[{"url":"https://www.pixiv.net/artworks/151703767","artist":"MikaPikazo","authorUrl":"https://www.pixiv.net/users/1039353","title":"Neon"}]}""",
        )
        assertNotNull(asciiAuthorUrl)
        assertEquals("1039353", asciiAuthorUrl!!.authorId)

        val historyEntries = listOf(
            TraceHistoryEntry(
                id = 10L,
                imageKey = "hk1",
                displayName = "art.png",
                artist = "ask_(askzy)",
                platform = "Danbooru",
                sourceUrl = "https://danbooru.donmai.us/posts/7654321",
                pid = "1890123456789012345",
                authorId = "askzy",
                originalSourceUrl = "https://x.com/askzy/status/1890123456789012345",
                originalPlatform = "X/Twitter",
            ),
        )
        assertEquals(1, TraceHistoryLogic.filterHistoryEntries(historyEntries, query = "askzy").size)
        assertEquals(1, TraceHistoryLogic.filterHistoryEntries(historyEntries, query = "1890123456").size)
        assertEquals(
            "https://www.pixiv.net/users/1039353",
            TraceHistoryLogic.guessArtistProfileUrl("MikaPikazo", "Pixiv", authorId = "1039353"),
        )
    }

    @Test
    fun externalAppLauncherNormalizesUrlsAndRanksPixivViewerFirst() {
        assertEquals(
            "https://www.pixiv.net/artworks/151703767",
            ExternalAppLauncher.normalizeUrlForLaunch("https://www.pixiv.net/member_illust.php?mode=medium&illust_id=151703767"),
        )
        assertEquals(
            "https://www.pixiv.net/artworks/151703767",
            ExternalAppLauncher.normalizeUrlForLaunch("https://i.pximg.net/img-original/img/151703767_p0.png"),
        )
        assertEquals(
            "https://x.com/askzy/status/123456789012345",
            ExternalAppLauncher.normalizeUrlForLaunch("https://mobile.twitter.com/askzy/status/123456789012345"),
        )

        val uris = ExternalAppLauncher.buildPixivCandidateUris("https://www.pixiv.net/artworks/151703767")
        assertEquals(
            listOf(
                "https://www.pixiv.net/artworks/151703767",
                "pixiv://illusts/151703767",
                "pxvek://artworks/151703767",
            ),
            uris,
        )

        val rPref = ExternalAppLauncher.rankPixivHandlerPackage("ceui.lisa.pixiv", "Shaft", preferredPackage = "ceui.lisa.pixiv")
        val rViewer = ExternalAppLauncher.rankPixivHandlerPackage(ExternalAppLauncher.PKG_PIXIV_VIEWER, "Pixiv Viewer")
        val rShaft = ExternalAppLauncher.rankPixivHandlerPackage("ceui.lisa.pixiv", "Pixiv-Shaft")
        val rOfficial = ExternalAppLauncher.rankPixivHandlerPackage("jp.pxv.android", "pixiv")
        assertTrue(rPref < rViewer)
        assertTrue(rViewer < rShaft)
        assertTrue(rShaft < rOfficial)

        assertTrue(ExternalAppLauncher.shouldPreferNativeAppFromWebView("https://www.pixiv.net/artworks/151703767"))
        assertTrue(ExternalAppLauncher.shouldPreferNativeAppFromWebView("https://x.com/askzy/status/1890123456789012345"))
        assertFalse(ExternalAppLauncher.shouldPreferNativeAppFromWebView("https://saucenao.com/search.php"))

        assertEquals(
            "在 Pixiv App / Viewer 打开",
            ExternalAppLauncher.openButtonLabelForUrl("https://www.pixiv.net/artworks/151703767"),
        )
        assertEquals(
            "在 X App 打开",
            ExternalAppLauncher.openButtonLabelForUrl("https://x.com/askzy/status/1890123456789012345"),
        )
    }

    @Test
    fun pixivAccountParsersAndSocialFollowLogicWorkCleanly() {
        // 1. Pixiv PHPSESSID & UID extraction
        assertEquals(
            "12345678_abcdef0123456789",
            PixivAccountClient.normalizePhpSessId("foo=bar; PHPSESSID=12345678_abcdef0123456789; baz=1"),
        )
        assertEquals(
            "12345678_real",
            PixivAccountClient.normalizePhpSessId("PHPSESSID=guest_abc; PHPSESSID=12345678_real"),
        )
        assertEquals(
            "12345678_abcdef0123456789",
            PixivAccountClient.normalizePhpSessId("12345678_abcdef0123456789"),
        )
        assertEquals("12345678", PixivAccountClient.extractUserIdFromPhpSessId("PHPSESSID=12345678_token"))

        // 2. Pixiv CSRF & Next.js __NEXT_DATA__ auth-state extraction
        val rawHtml = """<meta id="meta-global-data" data-user='{"token":"0123456789abcdef0123456789abcdef"}'>"""
        assertEquals("0123456789abcdef0123456789abcdef", PixivAccountClient.extractCsrfTokenFromHtml(rawHtml))
        val escapedHtml = """<meta name="global-data" content="{&quot;token&quot;:&quot;fedcba9876543210fedcba9876543210&quot;}">"""
        assertEquals("fedcba9876543210fedcba9876543210", PixivAccountClient.extractCsrfTokenFromHtml(escapedHtml))

        val nextLoggedInHtml = """
            <html><body><script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"isLoggedIn":true,"gaUserData":{"login":true,"userId":"12345678"},"serverSerializedPreloadedState":"{\"api\":{\"token\":\"b9362f6ecec3aaed6ca37e86c0562f43\"},\"userData\":{\"self\":{\"id\":\"12345678\",\"name\":\"DemoUser\"}}}"}}}</script></body></html>
        """.trimIndent()
        val loggedInState = PixivAccountClient.parsePixivPageAuthState(nextLoggedInHtml)
        assertEquals("b9362f6ecec3aaed6ca37e86c0562f43", loggedInState.csrfToken)
        assertEquals(true, loggedInState.isLoggedIn)
        assertEquals("12345678", loggedInState.userId)
        assertEquals("DemoUser", loggedInState.userName)
        assertEquals("b9362f6ecec3aaed6ca37e86c0562f43", PixivAccountClient.extractCsrfTokenFromHtml(nextLoggedInHtml))

        val nextLoggedOutHtml = """
            <html><body><script id="__NEXT_DATA__" type="application/json">{"props":{"pageProps":{"isLoggedIn":false,"gaUserData":{"login":false,"userId":""},"serverSerializedPreloadedState":"{\"api\":{\"token\":\"a092ff2d0ec751ce043281be334e94f2\"},\"userData\":{\"self\":null}}"}}}</script></body></html>
        """.trimIndent()
        val loggedOutState = PixivAccountClient.parsePixivPageAuthState(nextLoggedOutHtml)
        assertEquals(false, loggedOutState.isLoggedIn)
        assertEquals("a092ff2d0ec751ce043281be334e94f2", loggedOutState.csrfToken)

        val escapedNextRegexHtml = """<script>self.__next_f.push("{\"token\":\"b9362f6ecec3aaed6ca37e86c0562f43\"}")</script>"""
        assertEquals("b9362f6ecec3aaed6ca37e86c0562f43", PixivAccountClient.extractCsrfTokenFromHtml(escapedNextRegexHtml))
        val ttInputHtml = """<form><input type="hidden" name="tt" value="0123456789abcdef0123456789abcdef"/></form>"""
        assertEquals("0123456789abcdef0123456789abcdef", PixivAccountClient.extractCsrfTokenFromHtml(ttInputHtml))

        // 3. Pixiv user detail & follow action JSON parsing
        val followedInfo = PixivAccountClient.parsePixivUserDetailJson(
            """{"error":false,"body":{"userId":"1039353","name":"MikaPikazo","isFollowed":true}}""",
        )
        assertNotNull(followedInfo)
        assertEquals("1039353", followedInfo!!.userId)
        assertEquals("MikaPikazo", followedInfo.userName)
        assertTrue(followedInfo.isFollowed)

        val unfollowedInfo = PixivAccountClient.parsePixivUserDetailJson(
            """{"error":false,"body":{"userId":"1039353","name":"MikaPikazo","isFollowed":false}}""",
        )
        assertFalse(unfollowedInfo!!.isFollowed)
        assertNull(PixivAccountClient.parsePixivUserDetailJson("""{"error":true,"body":{}}"""))
        assertTrue(PixivAccountClient.parsePixivFollowActionJson("""{"error":false}""", 200).isSuccess)
        assertTrue(PixivAccountClient.parsePixivFollowActionJson("""{"error":true,"message":"bad token"}""", 200).isFailure)

        // 4. Target resolution for Pixiv (UID / PID fallback), X, and Danbooru -> Pixiv/X
        val pixivUidTarget = SocialFollowLogic.resolveFollowTarget(
            platform = "Pixiv",
            originalPlatform = "",
            authorId = "1039353",
            artist = "MikaPikazo",
            pid = "151703767",
            primaryUrl = "https://www.pixiv.net/artworks/151703767",
        )
        assertEquals(SocialPlatform.PIXIV, pixivUidTarget?.platform)
        assertEquals("1039353", pixivUidTarget?.accountId)
        assertEquals("pixiv:1039353", pixivUidTarget?.cacheKey)

        val pixivPidOnlyTarget = SocialFollowLogic.resolveFollowTarget(
            platform = "Pixiv",
            originalPlatform = "",
            authorId = "",
            artist = "",
            pid = "151703767",
            primaryUrl = "https://www.pixiv.net/artworks/151703767",
        )
        assertEquals(SocialPlatform.PIXIV, pixivPidOnlyTarget?.platform)
        assertEquals("", pixivPidOnlyTarget?.accountId)
        assertEquals("151703767", pixivPidOnlyTarget?.fallbackPid)

        val xFromDanbooru = SocialFollowLogic.resolveFollowTarget(
            platform = "Danbooru",
            originalPlatform = "X/Twitter",
            authorId = "askzy",
            artist = "ask_(askzy)",
            pid = "1890123456789012345",
            primaryUrl = "https://x.com/askzy/status/1890123456789012345",
            secondaryUrl = "https://danbooru.donmai.us/posts/7654321",
        )
        assertEquals(SocialPlatform.X, xFromDanbooru?.platform)
        assertEquals("askzy", xFromDanbooru?.accountId)
        assertEquals("x:askzy", xFromDanbooru?.cacheKey)

        // Non-Pixiv/X Danbooru post without resolved origin should NOT produce a follow target
        assertNull(
            SocialFollowLogic.resolveFollowTarget(
                platform = "Danbooru",
                originalPlatform = "",
                authorId = "",
                artist = "ask",
                pid = "7654321",
                primaryUrl = "https://danbooru.donmai.us/posts/7654321",
            ),
        )

        // 5. X cookie header & DOM probe parser
        assertTrue(SocialFollowLogic.hasXAuthCookies("guest_id=1; auth_token=abc; ct0=xyz"))
        assertFalse(SocialFollowLogic.hasXAuthCookies("guest_id=1; ct0=xyz"))
        val probe = SocialFollowLogic.parseXDomProbeResult(""""{\"status\":\"following\",\"displayName\":\"Mika\"}"""")
        assertEquals("following", probe.status)
        assertEquals("Mika", probe.displayName)
    }

    @Test
    fun appThemeModeParsingResolutionAndQuickToggleWorkCleanly() {
        assertEquals(AppThemeMode.SYSTEM, AppThemeMode.fromStorageKey(null))
        assertEquals(AppThemeMode.SYSTEM, AppThemeMode.fromStorageKey("unknown"))
        assertEquals(AppThemeMode.SYSTEM, AppThemeMode.fromStorageKey("system"))
        assertEquals(AppThemeMode.LIGHT, AppThemeMode.fromStorageKey("light"))
        assertEquals(AppThemeMode.DARK, AppThemeMode.fromStorageKey("DARK"))

        assertTrue(AppThemeMode.resolveIsDark(AppThemeMode.SYSTEM, systemDark = true))
        assertFalse(AppThemeMode.resolveIsDark(AppThemeMode.SYSTEM, systemDark = false))
        assertFalse(AppThemeMode.resolveIsDark(AppThemeMode.LIGHT, systemDark = true))
        assertTrue(AppThemeMode.resolveIsDark(AppThemeMode.DARK, systemDark = false))

        assertEquals(AppThemeMode.LIGHT, AppThemeMode.nextQuickToggleMode(AppThemeMode.SYSTEM, currentlyDark = true))
        assertEquals(AppThemeMode.DARK, AppThemeMode.nextQuickToggleMode(AppThemeMode.SYSTEM, currentlyDark = false))
        assertEquals(AppThemeMode.LIGHT, AppThemeMode.nextQuickToggleMode(AppThemeMode.DARK, currentlyDark = true))
        assertEquals(AppThemeMode.DARK, AppThemeMode.nextQuickToggleMode(AppThemeMode.LIGHT, currentlyDark = false))
    }

    @Test
    fun webSearchDispatchPolicyHandlesReloadTokensNavigationAndFilenames() {
        val base = WebSearchDispatchPolicy.buildBaseSearchToken("img1", 1234L, 567L)
        assertEquals("img1_1234_567", base)
        assertEquals("img1_1234_567", WebSearchDispatchPolicy.buildSlotToken(base, 0))
        assertEquals("img1_1234_567_r1", WebSearchDispatchPolicy.buildSlotToken(base, 1))
        assertEquals("img1_1234_567_r2", WebSearchDispatchPolicy.buildSlotToken(base, 2))

        assertTrue(WebSearchDispatchPolicy.isIgnorablePageUrl(null))
        assertTrue(WebSearchDispatchPolicy.isIgnorablePageUrl("  "))
        assertTrue(WebSearchDispatchPolicy.isIgnorablePageUrl("about:blank"))
        assertTrue(WebSearchDispatchPolicy.isIgnorablePageUrl("chrome-error://chromewebdata/"))
        assertTrue(WebSearchDispatchPolicy.isIgnorablePageUrl("data:text/html,abc"))
        assertFalse(WebSearchDispatchPolicy.isIgnorablePageUrl("https://ascii2d.net/"))

        assertTrue(
            WebSearchDispatchPolicy.shouldIgnorePageFinished(
                url = "about:blank",
                awaitingNavigationStart = false,
                isDirectMultipart = false,
            ),
        )
        assertTrue(
            WebSearchDispatchPolicy.shouldIgnorePageFinished(
                url = "chrome-error://chromewebdata/",
                awaitingNavigationStart = false,
                isDirectMultipart = true,
            ),
        )
        assertTrue(
            WebSearchDispatchPolicy.shouldIgnorePageFinished(
                url = "https://ascii2d.net/",
                awaitingNavigationStart = true,
                isDirectMultipart = false,
            ),
        )
        assertFalse(
            WebSearchDispatchPolicy.shouldIgnorePageFinished(
                url = "https://ascii2d.net/",
                awaitingNavigationStart = false,
                isDirectMultipart = false,
            ),
        )
        assertFalse(
            WebSearchDispatchPolicy.shouldIgnorePageFinished(
                url = "https://saucenao.com/",
                awaitingNavigationStart = true,
                isDirectMultipart = true,
            ),
        )

        assertEquals(
            "0123456789abcdef0123456789abcdef.jpg",
            WebSearchDispatchPolicy.sanitizeUploadFileName("0123456789abcdef0123456789abcdef.png"),
        )
        assertEquals("sample.jpg", WebSearchDispatchPolicy.sanitizeUploadFileName("sample.webp"))
        assertEquals("md5only.jpg", WebSearchDispatchPolicy.sanitizeUploadFileName("md5only"))
        assertEquals("query.jpg", WebSearchDispatchPolicy.sanitizeUploadFileName(""))

        assertTrue(WebSearchDispatchPolicy.shouldStartSlotsForSync(true, base, ""))
        assertFalse(WebSearchDispatchPolicy.shouldStartSlotsForSync(true, base, base))
        assertFalse(WebSearchDispatchPolicy.shouldStartSlotsForSync(false, base, ""))
        assertFalse(WebSearchDispatchPolicy.shouldStartSlotsForSync(true, "", ""))
    }

    @Test
    fun webViewUploadScriptsSupportRotatedTokensChallengesAndDarkBootstrap() {
        val site = DefaultSearchSites.builtInSites().first { it.id == "ascii2d" }
        val js = WebViewUploadScripts.buildAutoInjectScript(
            site = site,
            fileName = "0123456789abcdef.jpg",
            uploadToken = "tok1_r2",
        )
        assertTrue(js.contains("tok1_r2"))
        assertTrue(js.contains("__acgInjectTimer"))
        assertTrue(js.contains("shadowRoot"))
        assertTrue(js.contains("challenges.cloudflare.com"))

        val google = DefaultSearchSites.builtInSites().first { it.id == "google_lens" }
        val darkHtml = WebViewUploadScripts.buildDirectMultipartBootstrapHtml(
            site = google,
            fileName = "sample.jpg",
            darkTheme = true,
        )
        assertTrue(darkHtml.contains("#11131a"))
        assertTrue(darkHtml.contains("form.submit()"))
        assertTrue(darkHtml.contains("retryBtn"))

        // SauceNAO scraper strips the "Twitter " / "X " label and keeps the pixiv ID hint.
        val saucenaoScript = WebViewUploadScripts.buildResultExtractScript("saucenao", "tok1")
        assertTrue(saucenaoScript.contains("""replace(/^(?:twitter|x)\s+(?=@)/i, '')"""))
        assertTrue(saucenaoScript.contains("pixivIdHint"))
        assertTrue(saucenaoScript.contains("""\((?:pixiv|Pixiv)\s+(\d{2,12})\)"""))
    }

    @Test
    fun gelbooruPostHtmlParsesXAndPixivAndDanbooruSources() {
        // 1. Gelbooru post whose Source: is an X/Twitter status link, plus tag triple.
        val gelbooruXHtml = """
            <html><body>
              <div id="tag_list">
                <li class="tag-type-source">Source: <a rel="noopener noreferrer" href="https://twitter.com/NeoN_0000_/status/1890123456789012345">https://twitter.com/NeoN_0000_/status/1890123456789012345</a></li>
                <li class="tag-type-artist"><a href="index.php?page=post&amp;s=list&amp;tags=neo_n_0000_">neo_n_0000_</a></li>
                <li class="tag-type-copyright"><a href="index.php?page=post&amp;s=list&amp;tags=arknights">arknights</a></li>
                <li class="tag-type-character"><a href="index.php?page=post&amp;s=list&amp;tags=surtr_%28arknights%29">surtr_(arknights)</a></li>
                <li class="tag-type-general"><a href="index.php?page=post&amp;s=list&amp;tags=blue_sky">blue_sky</a></li>
              </div>
            </body></html>
        """.trimIndent()
        val gelbooruXOrigin = FilenameMetadataEnricher.parseGelbooruPostHtml(gelbooruXHtml, "332211")
        assertNotNull(gelbooruXOrigin)
        assertEquals("https://x.com/NeoN_0000_/status/1890123456789012345", gelbooruXOrigin!!.originalSourceUrl)
        assertEquals("X/Twitter", gelbooruXOrigin.originalPlatform)
        assertEquals("1890123456789012345", gelbooruXOrigin.pid)
        assertEquals("NeoN_0000_", gelbooruXOrigin.authorId)
        assertEquals("neo_n_0000_", gelbooruXOrigin.artist)
        assertEquals("arknights", gelbooruXOrigin.work)
        assertEquals("surtr_(arknights)", gelbooruXOrigin.character)
        assertEquals("332211", gelbooruXOrigin.postId)
        assertEquals("https://gelbooru.com/index.php?page=post&s=view&id=332211", gelbooruXOrigin.postUrl)

        // 2. Source is a Pixiv link hidden behind HTML entities (&amp;) in the href.
        val gelbooruPixivHtml = """
            <li class="tag-type-source">Source: <a href="https://www.pixiv.net/member_illust.php?mode=medium&amp;illust_id=151703767">pixiv</a></li>
            <li class="tag-type-artist"><a href="index.php?page=post&amp;s=list&amp;tags=mika_pikazo">mika_pikazo</a></li>
        """.trimIndent()
        val gelbooruPixivOrigin = FilenameMetadataEnricher.parseGelbooruPostHtml(gelbooruPixivHtml, "445566")
        assertNotNull(gelbooruPixivOrigin)
        assertEquals("https://www.pixiv.net/artworks/151703767", gelbooruPixivOrigin!!.originalSourceUrl)
        assertEquals("Pixiv", gelbooruPixivOrigin.originalPlatform)
        assertEquals("151703767", gelbooruPixivOrigin.pid)
        assertEquals("mika_pikazo", gelbooruPixivOrigin.artist)

        // 3. A plain-text Source URL (no anchor) is still recognised.
        val gelbooruPlainHtml = """
            <li class="tag-type-source">Source: https://x.com/askzy/status/1890999888777666555</li>
        """.trimIndent()
        val gelbooruPlainOrigin = FilenameMetadataEnricher.parseGelbooruPostHtml(gelbooruPlainHtml, "778899")
        assertNotNull(gelbooruPlainOrigin)
        assertEquals("https://x.com/askzy/status/1890999888777666555", gelbooruPlainOrigin!!.originalSourceUrl)
        assertEquals("askzy", gelbooruPlainOrigin.authorId)

        // 4. A Danbooru source must survive as the 1-hop follow-up target...
        val gelbooruDanbooruHtml = """
            <li class="tag-type-source">Source: <a href="https://danbooru.donmai.us/posts/7654321">danbooru</a></li>
        """.trimIndent()
        val gelbooruDanbooruOrigin = FilenameMetadataEnricher.parseGelbooruPostHtml(gelbooruDanbooruHtml, "112233")
        assertNotNull(gelbooruDanbooruOrigin)
        assertEquals("https://danbooru.donmai.us/posts/7654321", gelbooruDanbooruOrigin!!.originalSourceUrl)
        assertEquals("Danbooru", gelbooruDanbooruOrigin.originalPlatform)
        assertEquals("7654321", gelbooruDanbooruOrigin.pid)

        // ...while a Gelbooru self-link is excluded rather than treated as the original.
        val gelbooruSelfHtml = """
            <li class="tag-type-source">Source: <a href="https://gelbooru.com/index.php?page=post&amp;s=view&amp;id=999">self</a></li>
            <li class="tag-type-artist"><a href="index.php?page=post&amp;s=list&amp;tags=neo_n_0000_">neo_n_0000_</a></li>
        """.trimIndent()
        val gelbooruSelfOrigin = FilenameMetadataEnricher.parseGelbooruPostHtml(gelbooruSelfHtml, "332211")
        assertNotNull(gelbooruSelfOrigin)
        assertEquals("", gelbooruSelfOrigin!!.originalSourceUrl)
        assertEquals("", gelbooruSelfOrigin.originalPlatform)
        assertEquals("neo_n_0000_", gelbooruSelfOrigin.artist)

        assertNull(FilenameMetadataEnricher.parseGelbooruPostHtml("   "))
        assertNull(FilenameMetadataEnricher.parseGelbooruPostHtml("<html><body>no tags here</body></html>", "1"))
    }

    @Test
    fun moebooruPostJsonParsesYandereAndKonachanOrigins() {
        val yandereJson = """
            [{"id":1122334,"source":"https://twitter.com/askzy/status/1890123456789012345","tags":"artist:ask_(askzy) copyright:arknights character:surtr_(arknights) blue_sky"}]
        """.trimIndent()
        val yandereOrigin = FilenameMetadataEnricher.parseMoebooruPostJson(yandereJson, "yande.re")
        assertNotNull(yandereOrigin)
        assertEquals("https://x.com/askzy/status/1890123456789012345", yandereOrigin!!.originalSourceUrl)
        assertEquals("X/Twitter", yandereOrigin.originalPlatform)
        assertEquals("askzy", yandereOrigin.authorId)
        assertEquals("1890123456789012345", yandereOrigin.pid)
        assertEquals("ask_(askzy)", yandereOrigin.artist)
        assertEquals("arknights", yandereOrigin.work)
        assertEquals("surtr_(arknights)", yandereOrigin.character)
        assertEquals("https://yande.re/post/show/1122334", yandereOrigin.postUrl)

        val konachanJson = """
            {"id":445566,"source":"https://www.pixiv.net/artworks/151703767","tags":"artist:mika_pikazo copyright:hololive"}
        """.trimIndent()
        val konachanOrigin = FilenameMetadataEnricher.parseMoebooruPostJson(konachanJson, "https://konachan.com/")
        assertNotNull(konachanOrigin)
        assertEquals("https://www.pixiv.net/artworks/151703767", konachanOrigin!!.originalSourceUrl)
        assertEquals("Pixiv", konachanOrigin.originalPlatform)
        assertEquals("151703767", konachanOrigin.pid)
        assertEquals("mika_pikazo", konachanOrigin.artist)
        assertEquals("https://konachan.com/post/show/445566", konachanOrigin.postUrl)

        // Moebooru self-links are dropped, cross-booru links are kept for the 1-hop follow.
        val selfLink = FilenameMetadataEnricher.parseMoebooruPostJson(
            """[{"id":7,"source":"https://konachan.net/post/show/7","tags":"artist:ask"}]""",
            "konachan.com",
        )
        assertEquals("", selfLink?.originalSourceUrl)
        val crossLink = FilenameMetadataEnricher.parseMoebooruPostJson(
            """[{"id":8,"source":"https://danbooru.donmai.us/posts/7654321","tags":"artist:ask"}]""",
            "yande.re",
        )
        assertEquals("https://danbooru.donmai.us/posts/7654321", crossLink?.originalSourceUrl)

        assertNull(FilenameMetadataEnricher.parseMoebooruPostJson("not json", "yande.re"))
        assertNull(FilenameMetadataEnricher.parseMoebooruPostJson("[]", "yande.re"))
    }

    @Test
    fun gelbooruMoebooruCandidatesTriggerOriginEnrichment() {
        fun cand(platform: String, pid: String, originalSourceUrl: String = "") = WebExtractedCandidate(
            siteId = "saucenao",
            siteName = "SauceNAO",
            sourceUrl = when (platform) {
                "Gelbooru" -> "https://gelbooru.com/index.php?page=post&s=view&id=$pid"
                "Yande.re" -> "https://yande.re/post/show/$pid"
                "Konachan" -> "https://konachan.com/post/show/$pid"
                else -> ""
            },
            platform = platform,
            pid = pid,
            originalSourceUrl = originalSourceUrl,
        )

        for (platform in listOf("Gelbooru", "Yande.re", "Konachan")) {
            val clue = WebResultExtractor.toFilenameClueForEnrichment(cand(platform, "332211"))
            assertNotNull(clue)
            assertEquals(platform, clue!!.platform)
            assertEquals("332211", clue.pid)
            // Already-origin-resolved candidates need no enrichment.
            assertNull(
                WebResultExtractor.toFilenameClueForEnrichment(
                    cand(platform, "332211", originalSourceUrl = "https://www.pixiv.net/artworks/151703767"),
                ),
            )
        }
        // Platforms with no origin resolver must not be queued for booru enrichment.
        assertNull(WebResultExtractor.toFilenameClueForEnrichment(cand("E-Hentai", "12345")))
        assertNull(WebResultExtractor.toFilenameClueForEnrichment(cand("Gelbooru", "")))
    }

    @Test
    fun webResultBannerBeatsUnresolvedMd5ButNotResolvedFilename() {
        val liveWeb = WebExtractedCandidate(
            siteId = "saucenao",
            siteName = "SauceNAO",
            sourceUrl = "https://gelbooru.com/index.php?page=post&s=view&id=332211",
            platform = "Gelbooru",
            pid = "332211",
            artist = "neo_n_0000_",
        )

        // No live web candidate -> filename banner always wins.
        assertFalse(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = null,
                liveWebCand = null,
                isWebSearchBypassed = false,
            ),
        )

        // No filename clue at all -> web result wins.
        assertTrue(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = null,
                liveWebCand = liveWeb,
                isWebSearchBypassed = false,
            ),
        )

        // Unresolved MD5 placeholder must never hide the recognised web result.
        val md5Clue = FilenameSourceParser.parse("0123456789abcdef0123456789abcdef.png")
        assertEquals("MD5", md5Clue.platform)
        assertFalse(md5Clue.enriched)
        assertTrue(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = md5Clue,
                liveWebCand = liveWeb,
                isWebSearchBypassed = false,
            ),
        )

        // A resolved MD5 clue (now a Danbooru post) wins back the banner.
        val resolvedMd5 = md5Clue.copy(
            platform = "Danbooru",
            pid = "7654321",
            enriched = true,
            highConfidence = true,
            artist = "ask",
        )
        assertFalse(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = resolvedMd5,
                liveWebCand = liveWeb,
                isWebSearchBypassed = false,
            ),
        )

        // High-confidence filename clue normally wins, but a bypassed web search hands over
        // to the live web candidate.
        val pixivClue = FilenameSourceParser.parse("151703767_p0.png")
        assertTrue(pixivClue.matched && pixivClue.highConfidence)
        assertFalse(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = pixivClue,
                liveWebCand = liveWeb,
                isWebSearchBypassed = false,
            ),
        )
        assertTrue(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = pixivClue,
                liveWebCand = liveWeb,
                isWebSearchBypassed = true,
            ),
        )

        // Low-confidence clue with no artist/pid/origin is unresolved too.
        val blankClue = FilenameSourceParser.parse("random_artwork_name.png")
        assertFalse(blankClue.matched)
        assertTrue(
            WebResultExtractor.shouldPreferWebResultOverFilenameBanner(
                clue = blankClue,
                liveWebCand = liveWeb,
                isWebSearchBypassed = false,
            ),
        )
    }

    @Test
    fun socialFollowFallsBackToPrefixedXArtistOnGelbooru() {
        // Gelbooru post without a Source URL: the artist tag itself carries "Twitter @handle".
        val fromTwitterTag = SocialFollowLogic.resolveFollowTarget(
            platform = "Gelbooru",
            originalPlatform = "",
            authorId = "",
            artist = "Twitter @NeoN_0000_",
            pid = "332211",
            primaryUrl = "https://gelbooru.com/index.php?page=post&s=view&id=332211",
        )
        assertEquals(SocialPlatform.X, fromTwitterTag?.platform)
        assertEquals("NeoN_0000_", fromTwitterTag?.accountId)
        // X handles are case-insensitive, so the cache key normalises them to lower case.
        assertEquals("x:neon_0000_", fromTwitterTag?.cacheKey)

        val fromXTag = SocialFollowLogic.resolveFollowTarget(
            platform = "Konachan",
            originalPlatform = "",
            authorId = "neo_n_0000_",
            artist = "X @NeoN_0000_",
            pid = "445566",
            primaryUrl = "https://konachan.com/post/show/445566",
        )
        assertEquals(SocialPlatform.X, fromXTag?.platform)
        assertEquals("neo_n_0000_", fromXTag?.accountId)

        // Yande.re author tags often come as bare handles in the artist field.
        val fromBareHandle = SocialFollowLogic.resolveFollowTarget(
            platform = "Yande.re",
            originalPlatform = "",
            authorId = "askzy",
            artist = "twitter @askzy",
            pid = "1122334",
            primaryUrl = "https://yande.re/post/show/1122334",
        )
        assertEquals(SocialPlatform.X, fromBareHandle?.platform)
        assertEquals("askzy", fromBareHandle?.accountId)

        // A plain artist name with no X hint must not fabricate an X follow target.
        assertNull(
            SocialFollowLogic.resolveFollowTarget(
                platform = "Gelbooru",
                originalPlatform = "",
                authorId = "",
                artist = "ask_(askzy)",
                pid = "332211",
                primaryUrl = "https://gelbooru.com/index.php?page=post&s=view&id=332211",
            ),
        )

        // Reserved pseudo-handles stay rejected even with a prefix.
        assertNull(
            SocialFollowLogic.resolveFollowTarget(
                platform = "Gelbooru",
                originalPlatform = "",
                authorId = "",
                artist = "Twitter @home",
                pid = "332211",
                primaryUrl = "https://gelbooru.com/index.php?page=post&s=view&id=332211",
            ),
        )
    }

    @Test
    fun urlImageValidationAndRefererHintsWork() {
        assertTrue(OriginalImageDownloader.isHttpImageUrl("https://i.pximg.net/img-original/img/12345_p0.png"))
        assertTrue(OriginalImageDownloader.isHttpImageUrl("http://example.com/pic.jpg"))
        assertFalse(OriginalImageDownloader.isHttpImageUrl("file:///sdcard/a.png"))
        assertFalse(OriginalImageDownloader.isHttpImageUrl("not a url"))
        assertFalse(OriginalImageDownloader.isHttpImageUrl("https://example.com/with space.png"))

        assertEquals(
            "https://www.pixiv.net/",
            OriginalImageDownloader.inferRefererForUrl("https://i.pximg.net/img-original/img/12345_p0.png"),
        )
        assertEquals(
            "https://x.com/",
            OriginalImageDownloader.inferRefererForUrl("https://pbs.twimg.com/media/abc.jpg"),
        )
    }
}
