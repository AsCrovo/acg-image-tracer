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
    fun buildAutoInjectScript(site: SearchSiteConfig, fileName: String): String {
        val selectorJson = Json.encodeToString(site.inputSelector.ifBlank { "input[type='file']" })
        val preClickJson = Json.encodeToString(site.preClickSelector)
        val fileNameJson = Json.encodeToString(fileName.ifBlank { "query.jpg" })
        val postUrlJson = Json.encodeToString(site.postActionUrl)
        val fieldNameJson = Json.encodeToString(site.fileFieldName.ifBlank { "file" })
        val extraFieldsJson = Json.encodeToString(site.extraFields)
        val directPost = site.uploadStrategy == UploadStrategy.DIRECT_MULTIPART_POST && site.postActionUrl.isNotBlank()
        val autoSubmit = site.autoSubmitForm

        return """
            (function() {
              try {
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

                function findTargetInput() {
                  var selectors = $selectorJson.split(',').map(function(s){ return s.trim(); }).filter(Boolean);
                  for (var i = 0; i < selectors.length; i++) {
                    var el = document.querySelector(selectors[i]);
                    if (el && el.tagName === 'INPUT' && el.type === 'file') {
                      return el;
                    }
                  }
                  return document.querySelector("input[type='file']");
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
                var timer = setInterval(function() {
                  attempts++;
                  var found = findTargetInput();
                  if (found) {
                    clearInterval(timer);
                    injectIntoInput(found);
                  } else if (attempts >= 12) {
                    clearInterval(timer);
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
    fun buildDirectMultipartBootstrapHtml(site: SearchSiteConfig, fileName: String): String {
        val postUrlJson = Json.encodeToString(site.postActionUrl)
        val fieldNameJson = Json.encodeToString(site.fileFieldName.ifBlank { "file" })
        val fileNameJson = Json.encodeToString(fileName.ifBlank { "query.jpg" })
        val extraFieldsJson = Json.encodeToString(site.extraFields)
        val fallbackUrlJson = Json.encodeToString(site.url)
        val safeSiteName = site.name
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")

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
                  background: #f7f8fc; color: #333;
                }
                .spinner {
                  width: 32px; height: 32px; border: 3px solid #d0d5e8;
                  border-top-color: #4355b9; border-radius: 50%;
                  animation: spin 0.8s linear infinite; margin-bottom: 12px;
                }
                @keyframes spin { to { transform: rotate(360deg); } }
              </style>
            </head>
            <body>
              <div class="spinner"></div>
              <div>正在向 $safeSiteName 上传图片...</div>
              <script>
                (function() {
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

                    var form = document.createElement('form');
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
                    AcgTracerBridge.onAutoUploadState('SEARCHING', '正在直传提交...');
                    form.submit();
                  } catch (e) {
                    if (typeof AcgTracerBridge !== 'undefined') {
                      AcgTracerBridge.onAutoUploadState('ERROR', '直传失败: ' + e.message);
                    }
                  }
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
}
