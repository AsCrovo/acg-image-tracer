"""Tier-2 Playwright browser fallback engines (Google Lens & Yandex) for unmatched images."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Browser, Playwright, async_playwright

from .fast_engines import (
    EngineHit,
    EngineRateLimitedError,
    _parse_ascii2d_html,
    prepare_upload_jpeg,
)

logger = logging.getLogger(__name__)

HumanVerifyCallback = Callable[[str, str], Awaitable[bool]]


def is_human_challenge_html(title: str, html_snippet: str) -> bool:
    """Detect whether the current page is showing an interactive Cloudflare / human-verification gate."""
    t = (title or "").strip().lower()
    if (
        "just a moment" in t
        or "attention required" in t
        or "verify you are human" in t
    ):
        return True
    h = (html_snippet or "")[:4000]
    markers = (
        "challenges.cloudflare.com",
        'id="challenge-form"',
        "cf-turnstile",
        "Enable JavaScript and cookies to continue",
    )
    return any(m in h for m in markers)


class PlaywrightFallbackSearcher:
    """
    Launches an already-installed local browser (system Chrome -> Edge -> Playwright Firefox)
    and searches unmatched/ambiguous images via Google Lens, Yandex, and interactive Ascii2d.
    """

    def __init__(
        self,
        proxy_url: str = "",
        headless: bool = True,
        on_human_verify: HumanVerifyCallback | None = None,
    ) -> None:
        self.proxy_url = proxy_url.strip()
        self.headless = headless
        self.on_human_verify = on_human_verify
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._ascii2d_ctx: Any = None
        self._ascii2d_page: Any = None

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
        if self._ascii2d_ctx is not None:
            try:
                await self._ascii2d_ctx.close()
            except Exception:
                pass
            self._ascii2d_ctx = None
            self._ascii2d_page = None
        if self._browser is not None:
            await self._browser.close()
            self._browser = None
        if self._pw is not None:
            await self._pw.stop()
            self._pw = None

    async def _ensure_human_verified(self, page: Any, site_name: str) -> None:
        title = await page.title()
        snippet = (await page.content())[:4000]
        for _attempt in range(3):
            if not is_human_challenge_html(title, snippet):
                return
            try:
                await page.bring_to_front()
            except Exception:
                pass
            if self.on_human_verify is None:
                raise EngineRateLimitedError(
                    f"{site_name} 需要人工完成人机验证（当前非交互模式已跳过）",
                    is_daily_limit=True,
                )
            proceed = await self.on_human_verify(
                site_name,
                f"{site_name} 触发了人机验证，请在前台弹出的浏览器窗口中手动点击完成验证，然后再点击「✅ 我已完成验证，继续」。",
            )
            if not proceed:
                raise EngineRateLimitedError(
                    f"用户跳过本批 {site_name} 浏览器补搜",
                    is_daily_limit=True,
                )
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            title = await page.title()
            snippet = (await page.content())[:4000]

        if is_human_challenge_html(title, snippet):
            raise EngineRateLimitedError(
                f"{site_name} 仍停留在人机验证页面，本批已自动跳过",
                is_daily_limit=True,
            )

    async def _upload_and_submit_ascii2d(self, page: Any, img_bytes: bytes) -> None:
        file_input = page.locator("#file-form input[type='file'], input[type='file']").first
        await file_input.set_input_files(
            files=[{"name": "query.jpg", "mimeType": "image/jpeg", "buffer": img_bytes}]
        )
        async with page.expect_navigation(timeout=25_000):
            await page.evaluate(
                """
                () => {
                  const inp = document.querySelector("#file-form input[type='file'], input[type='file']");
                  const form = inp ? (inp.form || inp.closest('form')) : document.querySelector('#file-form, form');
                  if (!form) return;
                  const btn = form.querySelector("button[type='submit'], input[type='submit']");
                  if (typeof form.requestSubmit === 'function') {
                    btn ? form.requestSubmit(btn) : form.requestSubmit();
                  } else if (btn) {
                    btn.click();
                  } else {
                    form.submit();
                  }
                }
                """
            )
        await page.wait_for_load_state("domcontentloaded", timeout=15_000)

    async def search_ascii2d(self, image_path: Path, limit: int = 6) -> list[EngineHit]:
        if self._browser is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        if self._ascii2d_ctx is None or self._ascii2d_page is None:
            self._ascii2d_ctx = await self._browser.new_context(locale="ja-JP")
            self._ascii2d_page = await self._ascii2d_ctx.new_page()
        page = self._ascii2d_page

        try:
            await page.goto("https://ascii2d.net/", wait_until="domcontentloaded", timeout=25_000)
            await self._ensure_human_verified(page, "Ascii2d")

            await self._upload_and_submit_ascii2d(page, img_bytes)
            await self._ensure_human_verified(page, "Ascii2d")

            if "/search/" not in (page.url or ""):
                await self._upload_and_submit_ascii2d(page, img_bytes)
                await self._ensure_human_verified(page, "Ascii2d")

            color_url = str(page.url or "")
            color_limit = max(2, limit // 2) if "/color/" in color_url else limit
            merged: list[EngineHit] = []
            seen_urls: set[str] = set()
            for hit in _parse_ascii2d_html(await page.content(), color_url, limit=color_limit, mode="color"):
                key = hit.source_url or hit.title
                if key and key not in seen_urls:
                    seen_urls.add(key)
                    merged.append(hit)

            if "/color/" in color_url:
                bovw_url = color_url.replace("/color/", "/bovw/")
                await page.goto(bovw_url, wait_until="domcontentloaded", timeout=25_000)
                await self._ensure_human_verified(page, "Ascii2d")
                for hit in _parse_ascii2d_html(await page.content(), str(page.url or bovw_url), limit=limit, mode="bovw"):
                    key = hit.source_url or hit.title
                    if key and key not in seen_urls:
                        seen_urls.add(key)
                        merged.append(hit)
                        if len(merged) >= limit:
                            break
            return merged[:limit]
        except EngineRateLimitedError:
            raise
        except Exception as exc:
            logger.debug("Playwright Ascii2d search failed for %s: %s", image_path.name, exc)
            return []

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
