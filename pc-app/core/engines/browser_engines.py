"""Tier-2 Playwright browser fallback engines (Google Lens & Yandex) for unmatched images."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Browser, Playwright, async_playwright

from .fast_engines import EngineHit, prepare_upload_jpeg

logger = logging.getLogger(__name__)


class PlaywrightFallbackSearcher:
    """
    Launches an already-installed local browser (system Chrome -> Edge -> Playwright Firefox)
    and searches unmatched/ambiguous images via Google Lens and Yandex.
    """

    def __init__(self, proxy_url: str = "", headless: bool = True) -> None:
        self.proxy_url = proxy_url.strip()
        self.headless = headless
        self._pw: Playwright | None = None
        self._browser: Browser | None = None

    async def __aenter__(self) -> PlaywrightFallbackSearcher:
        self._pw = await async_playwright().start()
        launch_errors: list[str] = []
        proxy_cfg = {"server": self.proxy_url} if self.proxy_url else None

        candidates = [
            ("chromium", {"channel": "chrome", "headless": self.headless, "proxy": proxy_cfg}),
            ("chromium", {"channel": "msedge", "headless": self.headless, "proxy": proxy_cfg}),
            ("firefox", {"headless": self.headless, "proxy": proxy_cfg}),
        ]
        for engine_name, opts in candidates:
            clean_opts = {k: v for k, v in opts.items() if v is not None}
            try:
                launcher = getattr(self._pw, engine_name)
                self._browser = await launcher.launch(**clean_opts)
                break
            except Exception as exc:
                launch_errors.append(f"{engine_name}({clean_opts.get('channel', 'default')}): {exc}")

        if self._browser is None:
            raise RuntimeError("未能启动本地浏览器: " + " | ".join(launch_errors))
        return self

    async def __aexit__(self, *_args: Any) -> None:
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    async def search_google_lens(self, image_path: Path, limit: int = 5) -> list[EngineHit]:
        if self._browser is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        ctx = await self._browser.new_context(locale="zh-CN")
        page = await ctx.new_page()
        try:
            async def _serve_bootstrap(route):
                await route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body="""
                    <html><body>
                    <form id="f" method="POST" action="https://lens.google.com/v3/upload?hl=zh-CN" enctype="multipart/form-data">
                      <input id="inp" type="file" name="encoded_image" />
                    </form>
                    </body></html>
                    """,
                )

            await page.route("https://lens.google.com/__pc_tracer_upload__", _serve_bootstrap)
            await page.goto("https://lens.google.com/__pc_tracer_upload__", wait_until="domcontentloaded")
            await page.set_input_files(
                "#inp",
                files=[{"name": "query.jpg", "mimeType": "image/jpeg", "buffer": img_bytes}],
            )
            async with page.expect_navigation(timeout=25_000):
                await page.evaluate("document.getElementById('f').submit()")
            await page.wait_for_load_state("domcontentloaded", timeout=15_000)
            await page.wait_for_timeout(1500)

            raw_links = await page.evaluate(
                """
                () => {
                  const out = [];
                  const seen = new Set();
                  for (const a of document.querySelectorAll("a[href^='http']")) {
                    const href = a.href || '';
                    if (!href || seen.has(href)) continue;
                    if (href.includes('google.com/') || href.includes('gstatic.com') || href.includes('googleapis.com')) continue;
                    const text = (a.innerText || a.getAttribute('aria-label') || '').trim().replace(/\\s+/g, ' ');
                    if (text.length < 2) continue;
                    seen.add(href);
                    out.push({ title: text.slice(0, 120), url: href });
                    if (out.length >= 10) break;
                  }
                  return out;
                }
                """
            )
            hits: list[EngineHit] = []
            for item in raw_links[:limit]:
                url = str(item.get("url") or "")
                domain = urlparse(url).netloc
                hits.append(
                    EngineHit(
                        engine="GoogleLens",
                        title=str(item.get("title") or domain),
                        work=domain,
                        source_url=url,
                        post_url=page.url,
                    )
                )
            return hits
        except Exception as exc:
            logger.debug("Playwright Google Lens search failed for %s: %s", image_path.name, exc)
            return []
        finally:
            await ctx.close()

    async def search_yandex(self, image_path: Path, limit: int = 5) -> list[EngineHit]:
        if self._browser is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        ctx = await self._browser.new_context(locale="en-US")
        page = await ctx.new_page()
        try:
            async def _serve_bootstrap(route):
                await route.fulfill(
                    status=200,
                    content_type="text/html; charset=utf-8",
                    body="""
                    <html><body>
                    <form id="f" method="POST" action="https://yandex.com/images/search?rpt=imageview" enctype="multipart/form-data">
                      <input id="inp" type="file" name="upfile" />
                    </form>
                    </body></html>
                    """,
                )

            await page.route("https://yandex.com/__pc_tracer_upload__", _serve_bootstrap)
            await page.goto("https://yandex.com/__pc_tracer_upload__", wait_until="domcontentloaded")
            await page.set_input_files(
                "#inp",
                files=[{"name": "query.jpg", "mimeType": "image/jpeg", "buffer": img_bytes}],
            )
            async with page.expect_navigation(timeout=25_000):
                await page.evaluate("document.getElementById('f').submit()")
            await page.wait_for_load_state("domcontentloaded", timeout=15_000)
            await page.wait_for_timeout(1500)

            raw_links = await page.evaluate(
                """
                () => {
                  const out = [];
                  const seen = new Set();
                  const items = document.querySelectorAll(".CbirSites-Item, a[href^='http']");
                  for (const el of items) {
                    const a = el.tagName === 'A' ? el : el.querySelector("a[href^='http']");
                    if (!a) continue;
                    const href = a.href || '';
                    if (!href || seen.has(href)) continue;
                    if (href.includes('yandex.') || href.includes('yastatic.net')) continue;
                    const text = (el.innerText || a.innerText || '').trim().replace(/\\s+/g, ' ');
                    if (text.length < 2) continue;
                    seen.add(href);
                    out.push({ title: text.slice(0, 120), url: href });
                    if (out.length >= 10) break;
                  }
                  return out;
                }
                """
            )
            hits: list[EngineHit] = []
            for item in raw_links[:limit]:
                url = str(item.get("url") or "")
                domain = urlparse(url).netloc
                hits.append(
                    EngineHit(
                        engine="Yandex",
                        title=str(item.get("title") or domain),
                        work=domain,
                        source_url=url,
                        post_url=page.url,
                    )
                )
            return hits
        except Exception as exc:
            logger.debug("Playwright Yandex search failed for %s: %s", image_path.name, exc)
            return []
        finally:
            await ctx.close()
