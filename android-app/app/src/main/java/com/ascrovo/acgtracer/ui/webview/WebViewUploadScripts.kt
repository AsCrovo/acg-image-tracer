package com.ascrovo.acgtracer.ui.webview

import com.ascrovo.acgtracer.data.SearchSiteConfig
import com.ascrovo.acgtracer.data.UploadStrategy
import kotlinx.serialization.json.Json

object WebViewUploadScripts {

    /**
     * Builds the JavaScript snippet injected into a WebView to locate the file input,
     * synthesize a File from AcgTracerBridge.getImageBase64(), assign it via DataTransfer,
     * and optionally submit the parent form.
     */
    fun buildAutoInjectScript(
        site: SearchSiteConfig,
        fileName: String,
        uploadToken: String = "",
    ): String {
        val selectorJson = Json.encodeToString(site.inputSelector.ifBlank { "input[type='file']" })
        val preClickJson = Json.encodeToString(site.preClickSelector)
        val fileNameJson = Json.encodeToString(fileName.ifBlank { "query.jpg" })
        val postUrlJson = Json.encodeToString(site.postActionUrl)
        val fieldNameJson = Json.encodeToString(site.fileFieldName.ifBlank { "file" })
        val extraFieldsJson = Json.encodeToString(site.extraFields)
        val tokenJson = Json.encodeToString(uploadToken)
        val directPost = site.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST && site.postActionUrl.isNotBlank()
        val autoSubmit = site.autoSubmitForm

        return """
            (function() {
              try {
                var incomingToken = $tokenJson;
                if (incomingToken) {
                  window.__acgTracerCurrentToken = incomingToken;
                }
                if (window.__acgInjectTimer) {
                  clearInterval(window.__acgInjectTimer);
                  window.__acgInjectTimer = null;
                }
                if (window.__acgTracerUploadedToken === window.__acgTracerCurrentToken && window.__acgTracerCurrentToken) {
                  return;
                }
                if (typeof AcgTracerBridge === 'undefined') {
                  return;
                }
                var b64 = AcgTracerBridge.getImageBase64();
                var mime = AcgTracerBridge.getImageMime() || 'image/jpeg';
                var fname = $fileNameJson;
                if (!b64) {
                  AcgTracerBridge.onAutoUploadState('ERROR', '无法读取图片数据');
                  return;
                }

                function b64ToFile(base64, filename, mimeType) {
                  var bin = atob(base64);
                  var len = bin.length;
                  var arr = new Uint8Array(len);
                  for (var i = 0; i < len; i++) {
                    arr[i] = bin.charCodeAt(i);
                  }
                  var blob = new Blob([arr], { type: mimeType });
                  return new File([blob], filename, { type: mimeType, lastModified: Date.now() });
                }

                var fileObj = b64ToFile(b64, fname, mime);

                if ($directPost) {
                  var form = document.createElement('form');
                  form.method = 'POST';
                  form.action = $postUrlJson;
                  form.enctype = 'multipart/form-data';
                  form.style.display = 'none';
                  var dt = new DataTransfer();
                  dt.items.add(fileObj);
                  var inp = document.createElement('input');
                  inp.type = 'file';
                  inp.name = $fieldNameJson;
                  inp.files = dt.files;
                  form.appendChild(inp);
                  var extras = $extraFieldsJson;
                  Object.keys(extras).forEach(function(k) {
                    var h = document.createElement('input');
                    h.type = 'hidden';
                    h.name = k;
                    h.value = extras[k];
                    form.appendChild(h);
                  });
                  document.body.appendChild(form);
                  window.__acgTracerUploadedToken = window.__acgTracerCurrentToken;
                  AcgTracerBridge.onAutoUploadState('SEARCHING', '正在直传提交...');
                  form.submit();
                  return;
                }

                var selectors = $selectorJson.split(',').map(function(s){ return s.trim(); }).filter(Boolean);

                function findInRoot(root) {
                  if (!root || !root.querySelector) return null;
                  for (var i = 0; i < selectors.length; i++) {
                    var el = root.querySelector(selectors[i]);
                    if (el && el.tagName === 'INPUT' && el.type === 'file') {
                      return el;
                    }
                  }
                  var fallback = root.querySelector("input[type='file']");
                  if (fallback) return fallback;
                  if (root.querySelectorAll) {
                    var all = root.querySelectorAll('*');
                    for (var k = 0; k < all.length; k++) {
                      if (all[k].shadowRoot) {
                        var nested = findInRoot(all[k].shadowRoot);
                        if (nested) return nested;
                      }
                    }
                  }
                  return null;
                }

                function findTargetInput() {
                  return findInRoot(document);
                }

                function isChallengePage() {
                  try {
                    var title = (document.title || '');
                    var bodyTxt = document.body ? (document.body.innerText || '') : '';
                    if (/Just a moment|しばらくお待ちください|Attention Required|Verify you are human/i.test(title + ' ' + bodyTxt)) {
                      return true;
                    }
                    return !!document.querySelector("iframe[src*='challenges.cloudflare.com'], #challenge-running, #turnstile-wrapper");
                  } catch (e) {
                    return false;
                  }
                }

                function injectIntoInput(inputEl) {
                  var dt = new DataTransfer();
                  dt.items.add(fileObj);
                  inputEl.files = dt.files;
                  inputEl.dispatchEvent(new Event('input', { bubbles: true }));
                  inputEl.dispatchEvent(new Event('change', { bubbles: true }));
                  window.__acgTracerUploadedToken = window.__acgTracerCurrentToken;

                  if ($autoSubmit) {
                    var form = inputEl.form || inputEl.closest('form');
                    if (form) {
                      AcgTracerBridge.onAutoUploadState('SEARCHING', '已自动注入并提交');
                      setTimeout(function() {
                        try {
                          var submitBtn = form.querySelector("button[type='submit'], input[type='submit']");
                          if (typeof form.requestSubmit === 'function') {
                            if (submitBtn) form.requestSubmit(submitBtn);
                            else form.requestSubmit();
                          } else if (submitBtn) {
                            submitBtn.click();
                          } else {
                            form.submit();
                          }
                        } catch (e) {
                          form.submit();
                        }
                      }, 180);
                      return true;
                    }
                  }
                  AcgTracerBridge.onAutoUploadState('SEARCHING', '已注入图片等待结果');
                  return true;
                }

                var inputEl = findTargetInput();
                if (inputEl) {
                  injectIntoInput(inputEl);
                  return;
                }

                if (isChallengePage()) {
                  AcgTracerBridge.onAutoUploadState('NEED_ACTION', '等待站点安全验证，通过后将自动填入图片');
                  return;
                }

                var preSel = $preClickJson;
                if (preSel) {
                  var preList = preSel.split(',').map(function(s){ return s.trim(); }).filter(Boolean);
                  for (var j = 0; j < preList.length; j++) {
                    var trigger = document.querySelector(preList[j]);
                    if (trigger) {
                      trigger.click();
                      break;
                    }
                  }
                }

                var attempts = 0;
                window.__acgInjectTimer = setInterval(function() {
                  attempts++;
                  var found = findTargetInput();
                  if (found) {
                    clearInterval(window.__acgInjectTimer);
                    window.__acgInjectTimer = null;
                    injectIntoInput(found);
                  } else if (isChallengePage()) {
                    clearInterval(window.__acgInjectTimer);
                    window.__acgInjectTimer = null;
                    AcgTracerBridge.onAutoUploadState('NEED_ACTION', '等待站点安全验证，通过后将自动填入图片');
                  } else if (attempts >= 20) {
                    clearInterval(window.__acgInjectTimer);
                    window.__acgInjectTimer = null;
                    AcgTracerBridge.onAutoUploadState('NEED_ACTION', '请点页面上传图标(将自动填入原图)');
                  }
                }, 400);
              } catch (err) {
                if (typeof AcgTracerBridge !== 'undefined') {
                  AcgTracerBridge.onAutoUploadState('NEED_ACTION', '请手动点击上传(' + err.message + ')');
                }
              }
            })();
        """.trimIndent()
    }

    /**
     * Generates an instant local bootstrap HTML page that converts the bridge's base64 image
     * into a File via DataTransfer and submits a multipart/form-data POST directly to postActionUrl.
     */
    fun buildDirectMultipartBootstrapHtml(
        site: SearchSiteConfig,
        fileName: String,
        darkTheme: Boolean = false,
    ): String {
        val postUrlJson = Json.encodeToString(site.postActionUrl)
        val fieldNameJson = Json.encodeToString(site.fileFieldName.ifBlank { "file" })
        val fileNameJson = Json.encodeToString(fileName.ifBlank { "query.jpg" })
        val extraFieldsJson = Json.encodeToString(site.extraFields)
        val fallbackUrlJson = Json.encodeToString(site.url)
        val safeSiteName = site.name
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        val bgColor = if (darkTheme) "#11131a" else "#f7f8fc"
        val fgColor = if (darkTheme) "#e3e4ed" else "#333333"
        val ringBg = if (darkTheme) "#2a2d3a" else "#d0d5e8"
        val ringAccent = if (darkTheme) "#bac3ff" else "#4355b9"
        val btnBg = if (darkTheme) "#293ca0" else "#4355b9"
        val btnFg = if (darkTheme) "#dee0ff" else "#ffffff"

        return """
            <!DOCTYPE html>
            <html>
            <head>
              <meta charset="utf-8" />
              <meta name="viewport" content="width=device-width, initial-scale=1.0" />
              <style>
                body {
                  margin: 0; height: 100vh; display: flex; flex-direction: column;
                  align-items: center; justify-content: center; font-family: sans-serif;
                  background: $bgColor; color: $fgColor; padding: 16px; text-align: center;
                }
                .spinner {
                  width: 32px; height: 32px; border: 3px solid $ringBg;
                  border-top-color: $ringAccent; border-radius: 50%;
                  animation: spin 0.8s linear infinite; margin-bottom: 12px;
                }
                .retry-btn {
                  margin-top: 14px; padding: 9px 18px; border: none; border-radius: 10px;
                  background: $btnBg; color: $btnFg; font-size: 14px; font-weight: 600;
                  display: none;
                }
                @media (prefers-color-scheme: dark) {
                  body { background: #11131a; color: #e3e4ed; }
                  .spinner { border-color: #2a2d3a; border-top-color: #bac3ff; }
                  .retry-btn { background: #293ca0; color: #dee0ff; }
                }
                @keyframes spin { to { transform: rotate(360deg); } }
              </style>
            </head>
            <body>
              <div class="spinner"></div>
              <div id="statusMsg">正在向 $safeSiteName 上传图片...</div>
              <button id="retryBtn" class="retry-btn" type="button">重新上传</button>
              <script>
                (function() {
                  var submitted = false;
                  var retried = false;

                  function submitOnce(forceRetry) {
                    if (submitted && !forceRetry) return;
                    try {
                      if (typeof AcgTracerBridge === 'undefined') {
                        window.location.replace($fallbackUrlJson);
                        return;
                      }
                      var b64 = AcgTracerBridge.getImageBase64();
                      var mime = AcgTracerBridge.getImageMime() || 'image/jpeg';
                      if (!b64) {
                        AcgTracerBridge.onAutoUploadState('ERROR', '图片数据为空');
                        return;
                      }
                      var bin = atob(b64);
                      var len = bin.length;
                      var arr = new Uint8Array(len);
                      for (var i = 0; i < len; i++) arr[i] = bin.charCodeAt(i);
                      var blob = new Blob([arr], { type: mime });
                      var fileObj = new File([blob], $fileNameJson, { type: mime, lastModified: Date.now() });

                      var oldForm = document.getElementById('__acgDirectForm');
                      if (oldForm && oldForm.parentNode) {
                        oldForm.parentNode.removeChild(oldForm);
                      }

                      var form = document.createElement('form');
                      form.id = '__acgDirectForm';
                      form.method = 'POST';
                      form.action = $postUrlJson;
                      form.enctype = 'multipart/form-data';
                      var dt = new DataTransfer();
                      dt.items.add(fileObj);
                      var inp = document.createElement('input');
                      inp.type = 'file';
                      inp.name = $fieldNameJson;
                      inp.files = dt.files;
                      form.appendChild(inp);

                      var extras = $extraFieldsJson;
                      Object.keys(extras).forEach(function(k) {
                        var h = document.createElement('input');
                        h.type = 'hidden';
                        h.name = k;
                        h.value = extras[k];
                        form.appendChild(h);
                      });
                      document.body.appendChild(form);
                      submitted = true;
                      AcgTracerBridge.onAutoUploadState('SEARCHING', '正在直传提交...');
                      form.submit();
                    } catch (e) {
                      if (typeof AcgTracerBridge !== 'undefined') {
                        AcgTracerBridge.onAutoUploadState('ERROR', '直传失败: ' + e.message);
                      }
                    }
                  }

                  var btn = document.getElementById('retryBtn');
                  if (btn) {
                    btn.addEventListener('click', function() { submitOnce(true); });
                  }

                  if (document.readyState === 'loading') {
                    document.addEventListener('DOMContentLoaded', function() {
                      setTimeout(function() { submitOnce(false); }, 35);
                    });
                  } else {
                    setTimeout(function() { submitOnce(false); }, 35);
                  }

                  setTimeout(function() {
                    if (document.getElementById('retryBtn')) {
                      if (btn) btn.style.display = 'inline-block';
                      if (!retried) {
                        retried = true;
                        submitOnce(true);
                      }
                    }
                  }, 2200);
                })();
              </script>
            </body>
            </html>
        """.trimIndent()
    }

    /**
     * Intercepts clicks on Google's mobile camera / Search-by-image buttons so tapping them
     * triggers direct upload of the currently shared image instead of failing on intent:// links.
     */
    fun buildGoogleCameraInterceptScript(): String = """
        (function() {
          if (window.__acgGoogleCamHooked) return;
          window.__acgGoogleCamHooked = true;
          document.addEventListener('click', function(ev) {
            var target = ev.target;
            while (target && target !== document.body) {
              var aria = (target.getAttribute && (target.getAttribute('aria-label') || '')) || '';
              var hasLensAttr = target.hasAttribute && (target.hasAttribute('data-base-uri') || target.hasAttribute('data-capture-type'));
              if (
                hasLensAttr ||
                /按图|图片搜索|使用图片|search by image|google lens|search with google lens/i.test(aria)
              ) {
                ev.preventDefault();
                ev.stopPropagation();
                if (typeof AcgTracerBridge !== 'undefined' && typeof AcgTracerBridge.triggerDirectUpload === 'function') {
                  AcgTracerBridge.triggerDirectUpload();
                }
                return;
              }
              target = target.parentElement;
            }
          }, true);
        })();
    """.trimIndent()

    fun buildKeywordRedirectUrl(site: SearchSiteConfig, query: String): String {
        val encoded = java.net.URLEncoder.encode(query.trim(), "UTF-8")
        return when {
            site.uploadStrategy == UploadStrategy.CUSTOM_URL_TEMPLATE && site.url.contains("{query}") ->
                site.url.replace("{query}", encoded)
            site.id == "google_lens" -> "https://www.google.com/search?q=$encoded"
            site.id == "yandex" -> "https://yandex.com/images/search?text=$encoded"
            site.id == "bing_visual" -> "https://www.bing.com/images/search?q=$encoded"
            else -> "https://www.google.com/search?q=$encoded"
        }
    }

    /**
     * Generates a site-aware JavaScript extractor that scrapes candidate artwork URLs,
     * artists, titles, and similarities from live search-engine DOMs and reports back via
     * AcgTracerBridge.onExtractedResults(token, jsonPayload).
     */
    fun buildResultExtractScript(siteId: String, searchToken: String): String {
        val siteIdJson = Json.encodeToString(siteId)
        val tokenJson = Json.encodeToString(searchToken)

        return """
            (function() {
              try {
                if (typeof AcgTracerBridge === 'undefined' || typeof AcgTracerBridge.onExtractedResults !== 'function') {
                  return;
                }
                var siteId = $siteIdJson;
                var token = $tokenJson;
                if (window.__acgExtractTimer) {
                  clearInterval(window.__acgExtractTimer);
                  window.__acgExtractTimer = null;
                }
                window.__acgExtractToken = token;

                var ARTWORK_URL_RE = /(?:pixiv\.net\/(?:[a-z]{2}\/)?(?:artworks\/\d+|member_illust\.php\?[^#]*illust_id=\d+)|i\.pximg\.net\/.*\/\d{5,}_p\d+|(?:danbooru|safebooru)\.donmai\.us\/posts\/\d+|yande\.re\/post\/show\/\d+|konachan\.(?:com|net)\/post\/show\/\d+|gelbooru\.com\/index\.php\?[^#]*\bid=\d+|(?:x|twitter)\.com\/[A-Za-z0-9_]{1,30}\/status\/\d+|(?:e-hentai|exhentai)\.org\/g\/\d+\/[0-9a-f]+|nhentai\.net\/g\/\d+|chan\.sankakucomplex\.com\/(?:[a-z]{2}\/)?posts?\/[A-Za-z0-9]+|anilist\.co\/anime\/\d+|myanimelist\.net\/anime\/\d+|bilibili\.com\/opus\/\d+|t\.bilibili\.com\/\d+|artstation\.com\/artwork\/[A-Za-z0-9]+|zerochan\.net\/\d+|miyoushe\.com\/[^/]+\/article\/\d+)/i;

                function cleanText(s) {
                  return (s || '').replace(/\s+/g, ' ').trim();
                }

                function absUrl(href) {
                  if (!href) return '';
                  try { return new URL(href, location.href).href; } catch (e) { return href; }
                }

                function isArtworkLink(url) {
                  if (!url) return false;
                  if (ARTWORK_URL_RE.test(url)) return true;
                  try {
                    var decoded = decodeURIComponent(url);
                    return ARTWORK_URL_RE.test(decoded);
                  } catch (e) {
                    return false;
                  }
                }

                function extractCandidates() {
                  var curUrl = location.href || '';
                  if (ARTWORK_URL_RE.test(curUrl)) {
                    var navArtist = '';
                    var navAuthorUrl = '';
                    var authorLink = document.querySelector("a[href*='/users/'], a[href*='member.php?id=']");
                    if (authorLink) {
                      navAuthorUrl = absUrl(authorLink.getAttribute('href') || '');
                      navArtist = cleanText(authorLink.textContent);
                    }
                    return [{ url: curUrl, artist: navArtist, authorId: '', authorUrl: navAuthorUrl, title: cleanText(document.title), similarity: 100, bestMatch: true }];
                  }

                  var results = [];
                  if (siteId === 'saucenao') {
                    var rows = document.querySelectorAll('.result');
                    for (var i = 0; i < rows.length; i++) {
                      var row = rows[i];
                      if (row.id === 'result-hidden-notification' || row.classList.contains('hidden')) continue;
                      if (window.getComputedStyle(row).display === 'none') continue;
                      var simEl = row.querySelector('.resultsimilarityinfo');
                      var sim = simEl ? parseFloat(cleanText(simEl.textContent).replace('%', '')) : 0;
                      if (!sim || isNaN(sim)) continue;
                      var titleEl = row.querySelector('.resulttitle');
                      var title = titleEl ? cleanText(titleEl.textContent) : '';
                      var col = row.querySelector('.resultcontentcolumn') || row;
                      var colText = (col.innerText || col.textContent || '');
                      var artist = '';
                      var authorId = '';
                      var authorUrl = '';
                      var artMatch = colText.match(/(?:Creator|Member|Author|Artist)\s*:\s*([^\n\r]+)/i);
                      if (artMatch && artMatch[1]) {
                        artist = cleanText(artMatch[1]);
                        // SauceNAO sometimes prefixes handles as "Twitter @user" / "X @user".
                        artist = artist.replace(/^(?:twitter|x)\s+(?=@)/i, '');
                      }
                      var idMatch = colText.match(/(?:Member\s*ID|Creator\s*ID|Author\s*ID)\s*:\s*(\d+)/i);
                      if (idMatch && idMatch[1]) {
                        authorId = cleanText(idMatch[1]);
                      }
                      // SauceNAO prints "Creator: Name (pixiv 12345)" — keep the numeric
                      // Pixiv ID as a fallback hint for when no author link overrides it.
                      var pixivIdHint = '';
                      var creatorPixivMatch = colText.match(/\((?:pixiv|Pixiv)\s+(\d{2,12})\)/);
                      if (creatorPixivMatch && creatorPixivMatch[1]) {
                        pixivIdHint = creatorPixivMatch[1];
                      }
                      var anchors = row.querySelectorAll('.resultcontentcolumn a[href], .resulttable a[href]');
                      var bestUrl = '';
                      var fallbackUrl = '';
                      for (var j = 0; j < anchors.length; j++) {
                        var href = absUrl(anchors[j].getAttribute('href') || '');
                        if (!href || /saucenao\.com/i.test(href)) continue;
                        if (/pixiv\.net\/(?:[a-z]{2}\/)?users\/(\d+)|member\.php\?[^#]*\bid=(\d+)/i.test(href)) {
                          if (!authorUrl) authorUrl = href;
                          var pm = href.match(/(?:users\/|id=)(\d+)/i);
                          if (pm && pm[1] && !authorId) authorId = pm[1];
                          var aTxt = cleanText(anchors[j].textContent);
                          if (!artist && aTxt && aTxt.length <= 60) artist = aTxt;
                        } else if (/(?:x|twitter)\.com\/([A-Za-z0-9_]{1,30})/i.test(href)) {
                          if (!authorUrl) authorUrl = href;
                          var xm = href.match(/(?:x|twitter)\.com\/([A-Za-z0-9_]{1,30})/i);
                          if (xm && xm[1] && !/^(?:i|home|search)$/i.test(xm[1]) && !authorId) {
                            authorId = xm[1];
                          }
                          var xTxt = cleanText(anchors[j].textContent);
                          // Drop the redundant "Twitter " / "X " label SauceNAO prints
                          // before the handle, so only "@NeoN_0000_" survives.
                          xTxt = xTxt.replace(/^(?:twitter|x)\s+(?=@)/i, '');
                          if (!artist && xTxt && xTxt.length <= 60) artist = xTxt;
                        }
                        if (!bestUrl && isArtworkLink(href)) {
                          bestUrl = href;
                        } else if (!fallbackUrl) {
                          fallbackUrl = href;
                        }
                      }
                      if (!authorId && pixivIdHint) {
                        authorId = pixivIdHint;
                      }
                      results.push({
                        url: bestUrl || fallbackUrl,
                        artist: artist,
                        authorId: authorId,
                        authorUrl: authorUrl,
                        title: title,
                        similarity: sim,
                        bestMatch: i === 0
                      });
                    }
                  } else if (siteId === 'ascii2d') {
                    var boxes = document.querySelectorAll('.item-box');
                    for (var i = 1; i < boxes.length; i++) {
                      var box = boxes[i];
                      var links = box.querySelectorAll('.detail-box h6 a[href], .external a[href]');
                      var primaryUrl = '';
                      var title = '';
                      var artist = '';
                      var authorUrl = '';
                      var authorId = '';
                      for (var j = 0; j < links.length; j++) {
                        var href = absUrl(links[j].getAttribute('href') || '');
                        var txt = cleanText(links[j].textContent);
                        if (!href || /ascii2d\.net/i.test(href)) continue;
                        if (!primaryUrl && isArtworkLink(href)) {
                          primaryUrl = href;
                          if (txt) title = txt;
                        } else if (!authorUrl && /pixiv\.net\/(?:[a-z]{2}\/)?users\/(\d+)|(?:x|twitter)\.com\/([A-Za-z0-9_]{1,30})/i.test(href)) {
                          authorUrl = href;
                          var apm = href.match(/pixiv\.net\/(?:[a-z]{2}\/)?users\/(\d+)/i);
                          if (apm && apm[1]) authorId = apm[1];
                          var axm = href.match(/(?:x|twitter)\.com\/([A-Za-z0-9_]{1,30})/i);
                          if (!authorId && axm && axm[1] && !/^(?:i|home|search)$/i.test(axm[1])) authorId = axm[1];
                          if (!artist && txt && !/^(pixiv|twitter|x|detail|show)$/i.test(txt)) artist = txt;
                        } else if (!artist && txt && !/^(pixiv|twitter|x|detail|show)$/i.test(txt)) {
                          artist = txt;
                        }
                      }
                      if (primaryUrl) {
                        results.push({ url: primaryUrl, artist: artist, authorId: authorId, authorUrl: authorUrl, title: title, similarity: null, bestMatch: false });
                      }
                    }
                  } else if (siteId === 'iqdb' || siteId === 'iqdb_3d') {
                    var cards = document.querySelectorAll('#pages > div');
                    for (var i = 0; i < cards.length; i++) {
                      var card = cards[i];
                      var text = cleanText(card.textContent);
                      if (/Your image/i.test(text)) continue;
                      var th = card.querySelector('th');
                      var thText = th ? cleanText(th.textContent) : '';
                      var isBest = /Best match/i.test(thText);
                      var m = text.match(/(\d+(?:\.\d+)?)%\s*similarity/i);
                      var sim = m ? parseFloat(m[1]) : 0;
                      var anchors = card.querySelectorAll('a[href]');
                      for (var j = 0; j < anchors.length; j++) {
                        var href = absUrl(anchors[j].getAttribute('href') || '');
                        if (!href || /iqdb\.org/i.test(href)) continue;
                        results.push({ url: href, artist: '', title: '', similarity: sim || null, bestMatch: isBest });
                        break;
                      }
                    }
                  } else if (siteId === 'tracemoe') {
                    var links = document.querySelectorAll('a[href*="anilist.co/anime/"], a[href*="myanimelist.net/anime/"]');
                    for (var i = 0; i < links.length; i++) {
                      var href = absUrl(links[i].getAttribute('href') || '');
                      var card = links[i].closest('li, div[class], article, section') || links[i].parentElement;
                      var cardText = card ? cleanText(card.textContent) : '';
                      var m = cardText.match(/(\d+(?:\.\d+)?)%/);
                      var sim = m ? parseFloat(m[1]) : 0;
                      var title = cleanText(links[i].textContent);
                      if ((!title || /anilist|myanimelist/i.test(title)) && card) {
                        var hEl = card.querySelector('h1, h2, h3, h4, strong, [class*="title"]');
                        if (hEl) title = cleanText(hEl.textContent);
                      }
                      results.push({ url: href, artist: '', title: title, similarity: sim || null, bestMatch: i === 0 });
                    }
                  } else if (siteId === 'soutubot') {
                    var blocks = document.querySelectorAll('[class*="result"], [class*="card"], [class*="item"], article');
                    for (var i = 0; i < blocks.length; i++) {
                      var b = blocks[i];
                      var txt = cleanText(b.textContent);
                      var m = txt.match(/(\d+(?:\.\d+)?)%/);
                      if (!m) continue;
                      var sim = parseFloat(m[1]);
                      var anchors = b.querySelectorAll('a[href]');
                      var target = '';
                      var title = '';
                      for (var j = 0; j < anchors.length; j++) {
                        var href = absUrl(anchors[j].getAttribute('href') || '');
                        if (!href || /soutubot\.moe/i.test(href)) continue;
                        if (isArtworkLink(href) || !target) {
                          target = href;
                          title = cleanText(anchors[j].textContent) || title;
                          if (isArtworkLink(href)) break;
                        }
                      }
                      if (target) {
                        results.push({ url: target, artist: '', title: title, similarity: sim, bestMatch: i === 0 });
                      }
                    }
                  } else if (siteId === 'animetrace') {
                    var items = document.querySelectorAll('.el-table__row, [class*="result"] [class*="item"], [class*="character"], table tr');
                    for (var i = 0; i < items.length; i++) {
                      var txt = cleanText(items[i].textContent);
                      if (txt.length >= 2 && txt.length <= 120 && !/^(角色|作品|来自|相似度|Character|From)/.test(txt)) {
                        results.push({ url: '', artist: '', title: txt, similarity: null, bestMatch: i === 0 });
                      }
                    }
                  } else if (siteId === 'ehentai') {
                    var glinks = document.querySelectorAll('a[href*="/g/"]');
                    for (var i = 0; i < glinks.length; i++) {
                      var href = absUrl(glinks[i].getAttribute('href') || '');
                      if (!/(?:e-hentai|exhentai)\.org\/g\/\d+\/[0-9a-f]+/i.test(href)) continue;
                      var gl = glinks[i].querySelector('.glink') || glinks[i];
                      results.push({ url: href, artist: '', title: cleanText(gl.textContent), similarity: null, bestMatch: i === 0 });
                    }
                  } else {
                    var anchors = document.querySelectorAll('a[href]');
                    var seen = {};
                    for (var i = 0; i < anchors.length; i++) {
                      var href = absUrl(anchors[i].getAttribute('href') || '');
                      if (!href || seen[href] || !isArtworkLink(href)) continue;
                      seen[href] = true;
                      var title = cleanText(anchors[i].getAttribute('aria-label') || anchors[i].textContent);
                      if (title.length > 100) title = title.slice(0, 100);
                      results.push({ url: href, artist: '', title: title, similarity: null, bestMatch: false });
                      if (results.length >= 8) break;
                    }
                  }
                  return results.slice(0, 8);
                }

                function tryReport() {
                  if (window.__acgExtractToken !== token) {
                    if (window.__acgExtractTimer) {
                      clearInterval(window.__acgExtractTimer);
                      window.__acgExtractTimer = null;
                    }
                    return true;
                  }
                  var cands = extractCandidates();
                  if (cands.length > 0 || ARTWORK_URL_RE.test(location.href || '')) {
                    AcgTracerBridge.onExtractedResults(token, JSON.stringify({
                      pageUrl: location.href || '',
                      pageTitle: document.title || '',
                      candidates: cands
                    }));
                    if (cands.length > 0) {
                      if (window.__acgExtractTimer) {
                        clearInterval(window.__acgExtractTimer);
                        window.__acgExtractTimer = null;
                      }
                      return true;
                    }
                  }
                  return false;
                }

                if (tryReport()) return;

                var isSpa = /^(tracemoe|soutubot|animetrace|google_lens|yandex|copyseeker|baidu_image|bing_visual)$/.test(siteId);
                var maxAttempts = isSpa ? 10 : 1;
                var intervalMs = isSpa ? 1200 : 900;
                var attempts = 0;
                window.__acgExtractTimer = setInterval(function() {
                  attempts++;
                  var done = tryReport();
                  if (done || attempts >= maxAttempts) {
                    clearInterval(window.__acgExtractTimer);
                    window.__acgExtractTimer = null;
                  }
                }, intervalMs);
              } catch (e) {}
            })();
        """.trimIndent()
    }
}
