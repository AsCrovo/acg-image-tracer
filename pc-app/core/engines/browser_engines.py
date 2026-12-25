"""Tier-2 Playwright browser fallback engines (Google Lens & Yandex) for unmatched images."""

from __future__ import annotations

import asyncio
import logging
import threading
import time
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from playwright.async_api import Browser, Playwright, async_playwright

from ..config import APP_DIR
from ..verifier import classify_thumbnail_match
from .chrome_bridge import (
    DEFAULT_BROWSER_PROFILE_DIR,
    attach_existing_cdp_browser,
    open_system_chrome,
    open_unified_browser_session,
)
from .fast_engines import (
    EngineHit,
    EngineRateLimitedError,
    _parse_ascii2d_html,
    prepare_upload_jpeg,
)

logger = logging.getLogger(__name__)

HumanVerifyCallback = Callable[[str, str], Awaitable[bool]]
ASCII2D_PROFILE_DIR = DEFAULT_BROWSER_PROFILE_DIR
HUMAN_VERIFY_TIMEOUT_SEC = 300.0


async def wait_human_verify_event(
    event: threading.Event,
    *,
    is_cancelled: Callable[[], bool] | None = None,
    timeout_sec: float | None = None,
    poll_interval: float = 0.05,
) -> bool:
    """Wait for a ``threading.Event`` without parking an uncancellable thread.

    ``await asyncio.to_thread(event.wait)`` creates a worker thread that stays
    blocked until the event is set.  When the verification is instead resolved
    by the page poller (or the search is cancelled), that thread keeps
    ``asyncio.run`` waiting during executor shutdown and the calling QThread
    never finishes.  Polling in small async steps keeps the coroutine fully
    cancellable and lets the event loop exit immediately.

    Returns ``True`` when the event was set, ``False`` on cancellation or
    timeout.
    """

    deadline = (
        time.monotonic() + max(0.0, float(timeout_sec))
        if timeout_sec is not None
        else None
    )
    interval = max(0.01, float(poll_interval))
    while not event.is_set():
        if is_cancelled is not None and is_cancelled():
            return False
        if deadline is not None and time.monotonic() >= deadline:
            return False
        await asyncio.sleep(interval)
    return True


def is_human_challenge_html(title: str, html_snippet: str) -> bool:
    """Detect whether the current page is showing an interactive Cloudflare / human-verification gate."""
    t = (title or "").strip().lower()
    if any(
        tok in t
        for tok in (
            "just a moment",
            "attention required",
            "verify you are human",
            "one more step",
            "しばらくお待ちください",
            "请稍候",
            "稍等",
        )
    ):
        return True
    h = (html_snippet or "")[:6000]
    markers = (
        "challenges.cloudflare.com",
        'id="challenge-form"',
        'id="challenge-running"',
        "cf-turnstile",
        "_cf_chl_opt",
        "Enable JavaScript and cookies to continue",
        "Verify you are human",
        "人間であることを確認",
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
        launch_main_browser: bool = True,
        on_human_verify_resolved: Callable[[str], None] | None = None,
        use_system_chrome: bool = True,
        browser_executable: str = "",
        profile_dir: Path | str | None = None,
        human_verify_timeout_sec: float = HUMAN_VERIFY_TIMEOUT_SEC,
        prefer_existing_cdp: bool = True,
        cdp_endpoint_url: str = "",
    ) -> None:
        self.proxy_url = proxy_url.strip()
        self.headless = headless
        self.on_human_verify = on_human_verify
        self.launch_main_browser = launch_main_browser
        self.on_human_verify_resolved = on_human_verify_resolved
        self.use_system_chrome = use_system_chrome
        self.browser_executable = (browser_executable or "").strip()
        self.profile_dir = Path(profile_dir) if profile_dir else ASCII2D_PROFILE_DIR
        self.human_verify_timeout_sec = float(human_verify_timeout_sec)
        self.prefer_existing_cdp = prefer_existing_cdp
        self.cdp_endpoint_url = (cdp_endpoint_url or "").strip()
        self._pw: Playwright | None = None
        self._browser: Browser | None = None
        self._external_bridge: Any = None
        self._ascii2d_ctx: Any = None
        self._ascii2d_page: Any = None
        self._ascii2d_bridge: Any = None

    async def __aenter__(self) -> PlaywrightFallbackSearcher:
        self._pw = await async_playwright().start()
        if self.prefer_existing_cdp:
            ext = await attach_existing_cdp_browser(
                self._pw,
                explicit_endpoint=self.cdp_endpoint_url,
                create_new_tab=False,
                profile_dir=self.profile_dir,
            )
            if ext is not None:
                self._external_bridge = ext
                logger.debug("已复用已有浏览器 CDP (%s)", ext.source)
                return self

        if not self.launch_main_browser:
            return self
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
        if self._ascii2d_bridge is not None:
            # Closes ONLY our owned tab when attached to an external user browser;
            # terminates the browser only when we spawned it ourselves.
            with suppress(Exception):
                await self._ascii2d_bridge.close_session()
            self._ascii2d_bridge = None
            self._ascii2d_ctx = None
            self._ascii2d_page = None
        if self._ascii2d_page is not None and self._external_bridge is not None:
            with suppress(Exception):
                if not self._ascii2d_page.is_closed():
                    await self._ascii2d_page.close()
            self._ascii2d_page = None
        if self._external_bridge is not None:
            # NEVER close user's external browser or default context!
            with suppress(Exception):
                await self._external_bridge.close_session()
            self._external_bridge = None
        if self._ascii2d_ctx is not None:
            with suppress(Exception):
                await asyncio.wait_for(self._ascii2d_ctx.close(), timeout=10.0)
            self._ascii2d_ctx = None
            self._ascii2d_page = None
        if self._browser is not None:
            with suppress(Exception):
                await asyncio.wait_for(self._browser.close(), timeout=10.0)
            self._browser = None
        if self._pw is not None:
            with suppress(Exception):
                await asyncio.wait_for(self._pw.stop(), timeout=10.0)
            self._pw = None

    async def _ensure_ascii2d_page(self) -> Any:
        if self._ascii2d_page is not None:
            try:
                if not self._ascii2d_page.is_closed():
                    return self._ascii2d_page
            except Exception:
                pass
            self._ascii2d_page = None
        if self._pw is None:
            raise RuntimeError("Playwright 尚未初始化")

        if self._external_bridge is not None:
            page = await self._external_bridge.context.new_page()
            self._ascii2d_page = page
            try:
                await page.goto("https://ascii2d.net/", wait_until="domcontentloaded", timeout=30_000)
            except Exception as exc:
                logger.debug("已有浏览器新标签打开 ascii2d 失败: %s", exc)
            if self.on_human_verify is not None:
                with suppress(Exception):
                    await page.bring_to_front()
            return self._ascii2d_page

        if self.use_system_chrome or self.prefer_existing_cdp:
            bridge, bridge_error = await self._open_system_chrome_bridge()
            if bridge is not None:
                self._ascii2d_bridge = bridge
                self._ascii2d_page = bridge.page
                return self._ascii2d_page
            logger.debug("系统 Chrome 桥接不可用，回退到 Playwright 内置浏览器: %s", bridge_error)

        self.profile_dir.mkdir(parents=True, exist_ok=True)
        proxy_cfg = {"server": self.proxy_url} if self.proxy_url else None
        attempts = [
            ("chromium", {"channel": "chrome", "headless": False, "proxy": proxy_cfg, "locale": "ja-JP"}),
            ("chromium", {"channel": "msedge", "headless": False, "proxy": proxy_cfg, "locale": "ja-JP"}),
            ("firefox", {"headless": False, "proxy": proxy_cfg, "locale": "ja-JP"}),
        ]
        errors: list[str] = []
        for eng, opts in attempts:
            clean_opts = {k: v for k, v in opts.items() if v is not None}
            try:
                launcher = getattr(self._pw, eng)
                self._ascii2d_ctx = await launcher.launch_persistent_context(str(self.profile_dir), **clean_opts)
                self._ascii2d_page = self._ascii2d_ctx.pages[0] if self._ascii2d_ctx.pages else await self._ascii2d_ctx.new_page()
                return self._ascii2d_page
            except Exception as exc:
                errors.append(f"{eng}: {exc}")
        raise RuntimeError("未能启动 Ascii2d 浏览器窗口: " + " | ".join(errors))

    async def _open_system_chrome_bridge(self) -> tuple[Any | None, str]:
        """Attach to existing remote-debugging Chrome/Edge or launch our unified real Chrome profile."""
        if self._pw is None:
            return None, "Playwright 尚未初始化"
        try:
            bridge = await open_unified_browser_session(
                self._pw,
                profile_dir=self.profile_dir,
                proxy_url=self.proxy_url,
                executable=self.browser_executable,
                start_url="https://ascii2d.net/",
                prefer_existing_cdp=self.prefer_existing_cdp,
                cdp_endpoint_url=self.cdp_endpoint_url,
                create_new_tab=True,
                allow_managed_fallback=self.use_system_chrome,
            )
        except Exception as exc:
            return None, str(exc)
        if self.on_human_verify is not None:
            with suppress(Exception):
                await bridge.page.bring_to_front()
        return bridge, ""

    async def _ensure_human_verified(self, page: Any, site_name: str) -> None:
        title = await page.title()
        snippet = (await self._safe_content(page))[:6000]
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

            msg = f"{site_name} 触发了人机验证，请在前台弹出的浏览器窗口中手动点击完成验证（完成后程序会自动识别，也可点击「✅ 我已完成验证，继续」）。"
            verify_task = asyncio.create_task(self.on_human_verify(site_name, msg))
            poll_task: asyncio.Task[Any] | None = None
            timeout_sec = max(0.1, float(self.human_verify_timeout_sec))
            try:
                if hasattr(page, "url"):
                    async def _poll_resolved() -> bool:
                        while True:
                            await asyncio.sleep(1.0)
                            try:
                                if callable(getattr(page, "is_closed", None)) and page.is_closed():
                                    return False
                                t_now = await page.title()
                                s_now = (await self._safe_content(page, attempts=2))[:6000]
                                if t_now and not is_human_challenge_html(t_now, s_now):
                                    return True
                            except asyncio.CancelledError:
                                raise
                            except Exception:
                                continue

                    poll_task = asyncio.create_task(_poll_resolved())
                    done, pending = await asyncio.wait(
                        {verify_task, poll_task},
                        timeout=timeout_sec,
                        return_when=asyncio.FIRST_COMPLETED,
                    )
                    for p_task in pending:
                        p_task.cancel()
                    for p_task in pending:
                        with suppress(asyncio.CancelledError, Exception):
                            await p_task
                    if not done:
                        raise EngineRateLimitedError(
                            f"{site_name} 人机验证等待超时（{int(timeout_sec)} 秒），已跳过",
                            is_daily_limit=True,
                        )
                    if verify_task in done:
                        proceed = bool(verify_task.result())
                    else:
                        proceed = bool(poll_task.result())
                else:
                    try:
                        proceed = bool(await asyncio.wait_for(verify_task, timeout=timeout_sec))
                    except asyncio.TimeoutError:
                        raise EngineRateLimitedError(
                            f"{site_name} 人机验证等待超时（{int(timeout_sec)} 秒），已跳过",
                            is_daily_limit=True,
                        ) from None
            finally:
                for task in (verify_task, poll_task):
                    if task is not None and not task.done():
                        task.cancel()
                        with suppress(asyncio.CancelledError, Exception):
                            await task

            if not proceed:
                raise EngineRateLimitedError(
                    f"用户跳过本批 {site_name} 浏览器补搜",
                    is_daily_limit=True,
                )
            if self.on_human_verify_resolved is not None:
                with suppress(Exception):
                    self.on_human_verify_resolved(site_name)
            try:
                await page.wait_for_load_state("domcontentloaded", timeout=10_000)
            except Exception:
                pass
            title = await page.title()
            snippet = (await self._safe_content(page))[:6000]

        if is_human_challenge_html(title, snippet):
            raise EngineRateLimitedError(
                f"{site_name} 仍停留在人机验证页面，本批已自动跳过",
                is_daily_limit=True,
            )

    async def _upload_and_submit_ascii2d(self, page: Any, img_bytes: bytes) -> str:
        file_input = page.locator("input#file-form, #file_upload input[type='file'], input[type='file']").first
        await file_input.set_input_files(
            files=[{"name": "query.jpg", "mimeType": "image/jpeg", "buffer": img_bytes}]
        )
        submit_mode = "auto"
        # Depending on the uploaded payload ascii2d either self-submits on the
        # file `change` event or waits for the search button. Probe briefly, then
        # submit explicitly — never click after a navigation already started,
        # because that races into "Execution context was destroyed".
        deadline = asyncio.get_running_loop().time() + 1.5
        while asyncio.get_running_loop().time() < deadline:
            if "/search/" in str(getattr(page, "url", "") or ""):
                break
            await asyncio.sleep(0.15)
        else:
            submit_mode = "manual"
            with suppress(Exception):
                await page.evaluate(
                    """
                    () => {
                      const inp = document.querySelector("input#file-form, #file_upload input[type='file'], input[type='file']");
                      const form = inp ? (inp.form || inp.closest('form')) : document.querySelector('#file_upload, form');
                      if (!form) return;
                      const btn = form.querySelector("button[type='submit'], button[name='search'], input[type='submit']");
                      if (btn) {
                        btn.click();
                      } else if (typeof form.requestSubmit === 'function') {
                        form.requestSubmit();
                      } else {
                        form.submit();
                      }
                    }
                    """
                )
        try:
            await page.wait_for_load_state("domcontentloaded", timeout=15_000)
        except Exception:
            pass
        logger.debug("Ascii2d 上传提交方式: %s url=%s", submit_mode, getattr(page, "url", ""))
        return submit_mode

    async def _settle_ascii2d_page(self, page: Any, timeout_sec: float = 20.0) -> bool:
        """Wait until ascii2d shows a result body (nudging the load state while it commits)."""
        deadline = asyncio.get_running_loop().time() + timeout_sec
        while asyncio.get_running_loop().time() < deadline:
            try:
                url = str(getattr(page, "url", "") or "")
                if "/search/color/" in url or "/search/bovw/" in url:
                    html = await self._safe_content(page)
                    if "item-box" in html:
                        return True
                else:
                    with suppress(Exception):
                        await page.wait_for_load_state("domcontentloaded", timeout=5_000)
            except Exception:
                pass
            await asyncio.sleep(0.4)
        return False

    async def _safe_content(self, page: Any, attempts: int = 5) -> str:
        """``page.content()`` throws while a navigation is committing; retry until it settles."""
        for _ in range(max(1, attempts)):
            try:
                return await page.content()
            except Exception:
                await asyncio.sleep(0.5)
        return ""

    async def search_ascii2d(
        self,
        image_path: Path,
        limit: int = 6,
        orig_dhash: int = 0,
        max_hamming: int = 12,
    ) -> list[EngineHit]:
        if self._pw is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        page = await self._ensure_ascii2d_page()

        try:
            await page.goto("https://ascii2d.net/", wait_until="domcontentloaded", timeout=25_000)
            await self._ensure_human_verified(page, "Ascii2d")

            await self._upload_and_submit_ascii2d(page, img_bytes)
            await self._settle_ascii2d_page(page)
            await self._ensure_human_verified(page, "Ascii2d")

            cur_url = str(page.url or "")
            if "/search/color/" not in cur_url and "/search/bovw/" not in cur_url:
                await page.goto("https://ascii2d.net/", wait_until="domcontentloaded", timeout=25_000)
                await self._ensure_human_verified(page, "Ascii2d")
                await self._upload_and_submit_ascii2d(page, img_bytes)
                await self._settle_ascii2d_page(page)
                await self._ensure_human_verified(page, "Ascii2d")
                cur_url = str(page.url or "")

            if "/search/color/" not in cur_url and "/search/bovw/" not in cur_url:
                return []

            color_limit = max(3, limit // 2) if "/search/color/" in cur_url else limit
            merged: list[EngineHit] = []
            seen_urls: set[str] = set()
            color_html = await self._safe_content(page)
            for hit in _parse_ascii2d_html(color_html, cur_url, limit=color_limit, mode="color"):
                key = hit.source_url or hit.title
                if key and key not in seen_urls:
                    seen_urls.add(key)
                    merged.append(hit)

            if "/search/color/" in cur_url:
                bovw_url = cur_url.replace("/search/color/", "/search/bovw/")
                await page.goto(bovw_url, wait_until="domcontentloaded", timeout=25_000)
                await self._ensure_human_verified(page, "Ascii2d")
                await self._settle_ascii2d_page(page)
                bovw_html = await self._safe_content(page)
                for hit in _parse_ascii2d_html(
                    bovw_html, str(page.url or bovw_url), limit=limit, mode="bovw"
                ):
                    key = hit.source_url or hit.title
                    if key and key not in seen_urls:
                        seen_urls.add(key)
                        merged.append(hit)
                        if len(merged) >= limit:
                            break

            if orig_dhash != 0 and merged and hasattr(page, "request"):
                checked = 0
                for hit in merged:
                    thumb = hit.preview_url.strip()
                    if not thumb.startswith(("http://", "https://")):
                        continue
                    checked += 1
                    try:
                        resp = await page.request.get(thumb, timeout=5000)
                        if resp.ok:
                            verdict = classify_thumbnail_match(
                                orig_dhash=orig_dhash,
                                thumb_bytes=await resp.body(),
                                max_hamming=max_hamming,
                            )
                            if verdict is not None:
                                dist, verified, rejected = verdict
                                hit.extra = dict(hit.extra or {})
                                hit.extra["thumb_dhash_dist"] = dist
                                if verified:
                                    hit.extra["thumb_verified"] = True
                                elif rejected:
                                    hit.extra["visual_rejected"] = True
                    except Exception:
                        pass
                    if checked >= 4:
                        break

            return merged[:limit]
        except EngineRateLimitedError:
            raise
        except Exception as exc:
            logger.debug("Playwright Ascii2d search failed for %s: %s", image_path.name, exc)
            return []

    async def _open_search_tab(self, locale: str) -> tuple[Any, Any, bool]:
        """Open an isolated tab (reusing user's CDP browser if attached) and return ``(ctx, page, close_ctx)``."""
        if self._external_bridge is not None:
            page = await self._external_bridge.context.new_page()
            return self._external_bridge.context, page, False
        if self._browser is None:
            raise RuntimeError("无可用浏览器实例")
        ctx = await self._browser.new_context(locale=locale)
        page = await ctx.new_page()
        return ctx, page, True

    async def search_google_lens(self, image_path: Path, limit: int = 5) -> list[EngineHit]:
        if self._browser is None and self._external_bridge is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        ctx, page, close_ctx = await self._open_search_tab("zh-CN")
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
            if close_ctx:
                await ctx.close()
            else:
                with suppress(Exception):
                    await page.close()

    async def search_yandex(self, image_path: Path, limit: int = 5) -> list[EngineHit]:
        if self._browser is None and self._external_bridge is None:
            return []
        img_bytes = prepare_upload_jpeg(image_path, max_side=1280, quality=86)
        ctx, page, close_ctx = await self._open_search_tab("en-US")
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
            if close_ctx:
                await ctx.close()
            else:
                with suppress(Exception):
                    await page.close()
