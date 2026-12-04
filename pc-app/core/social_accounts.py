"""Pixiv & X (Twitter) local account linkage: follow status detection and one-tap follow/unfollow."""

from __future__ import annotations

import asyncio
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any

import httpx

from .config import APP_DIR
from .engines.fast_engines import USER_AGENT

logger = logging.getLogger(__name__)

SOCIAL_PROFILE_DIR = APP_DIR / "social_browser_profile"

_PHPSESSID_PAIR_RE = re.compile(r"(?:^|[;\s])PHPSESSID=([^;\s]+)", re.IGNORECASE)
_UID_PREFIX_RE = re.compile(r"^(\d+)_")
_CSRF_PATTERNS = (
    re.compile(r'"token"\s*:\s*"([a-fA-F0-9]{32})"'),
    re.compile(r"&quot;token&quot;\s*:\s*&quot;([a-fA-F0-9]{32})&quot;"),
    re.compile(r"""token\s*=\s*['"]([a-fA-F0-9]{32})['"]"""),
)
_PIXIV_USER_URL_RE = re.compile(
    r"https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?(?:users/|member\.php\?[^#]*\bid=)(\d+)",
    re.IGNORECASE,
)
_PIXIV_ILLUST_URL_RE = re.compile(
    r"https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?(?:artworks/|member_illust\.php\?[^#]*\billust_id=)(\d+)",
    re.IGNORECASE,
)
_X_URL_HANDLE_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})(?:/status/\d+|/?$|[?#])",
    re.IGNORECASE,
)
_BARE_HANDLE_RE = re.compile(r"^[A-Za-z0-9_]{1,30}$")
_RESERVED_X_HANDLES = {
    "i",
    "home",
    "search",
    "explore",
    "intent",
    "hashtag",
    "settings",
    "login",
    "account",
    "notifications",
    "messages",
}


def normalize_pixiv_phpsessid(raw: str) -> str:
    """Extract clean PHPSESSID token from either raw token text or a Cookie header string."""
    trimmed = (raw or "").strip()
    if not trimmed:
        return ""
    m = _PHPSESSID_PAIR_RE.search(trimmed)
    if m:
        return m.group(1).strip()
    if ";" in trimmed:
        for part in trimmed.split(";"):
            clean = part.strip()
            if clean.lower().startswith("phpsessid="):
                return clean.split("=", 1)[1].strip()
    if trimmed.lower().startswith("phpsessid="):
        return trimmed.split("=", 1)[1].strip()
    return trimmed


def extract_pixiv_user_id_from_sess(sess_id: str) -> str:
    """Extract the leading numeric user ID from a Pixiv PHPSESSID value."""
    norm = normalize_pixiv_phpsessid(sess_id)
    m = _UID_PREFIX_RE.match(norm)
    return m.group(1) if m else ""


def extract_pixiv_csrf_token(html: str) -> str:
    """Extract the 32-hex x-csrf-token from Pixiv HTML (supports HTML-escaped quotes)."""
    if not html:
        return ""
    for pat in _CSRF_PATTERNS:
        m = pat.search(html)
        if m:
            return m.group(1)
    return ""


def parse_pixiv_user_detail(payload: dict[str, Any] | None) -> dict[str, Any] | None:
    """Parse /ajax/user/{id} JSON payload cleanly, requiring explicit boolean isFollowed."""
    if not isinstance(payload, dict) or payload.get("error"):
        return None
    body = payload.get("body")
    if not isinstance(body, dict):
        return None
    followed = body.get("isFollowed")
    if not isinstance(followed, bool):
        return None
    return {
        "user_id": str(body.get("userId") or "").strip(),
        "user_name": str(body.get("name") or "").strip(),
        "is_followed": followed,
    }


def resolve_follow_target_from_item(
    scored: dict[str, Any] | None,
    clue: dict[str, Any] | None,
    engine_hits: list[dict[str, Any]] | None,
) -> dict[str, str] | None:
    """Resolve followable Pixiv or X author target from scored item metadata + engine hits."""
    scored = scored or {}
    clue = clue or {}
    hits = engine_hits or []

    urls: list[str] = []
    for cand_url in (
        scored.get("best_original_source_url"),
        scored.get("best_source_url"),
        clue.get("original_source_url"),
        clue.get("source_url"),
        clue.get("post_url"),
    ):
        u = str(cand_url or "").strip()
        if u and u not in urls:
            urls.append(u)
    for h in hits:
        extra = h.get("extra") or {}
        for u in (
            extra.get("original_source_url"),
            extra.get("author_url"),
            h.get("source_url"),
            h.get("post_url"),
        ):
            s = str(u or "").strip()
            if s and s not in urls:
                urls.append(s)

    orig_platform = str(clue.get("original_platform") or "").strip().lower()
    base_platform = str(clue.get("platform") or "").strip().lower()
    author_id = str(scored.get("best_author_id") or clue.get("author_id") or "").strip()
    pid = str(scored.get("best_pid") or clue.get("pid") or "").strip()
    artist = str(scored.get("best_artist") or clue.get("artist") or "").strip()

    is_x = (
        ("twitter" in orig_platform or orig_platform == "x" or orig_platform.startswith("x/"))
        or (not orig_platform and ("twitter" in base_platform or base_platform == "x" or base_platform.startswith("x/")))
        or any("x.com/" in u.lower() or "twitter.com/" in u.lower() for u in urls[:2])
    )
    is_pixiv = (
        ("pixiv" in orig_platform)
        or (not orig_platform and "pixiv" in base_platform)
        or any("pixiv.net/" in u.lower() or "pximg.net/" in u.lower() for u in urls[:2])
    )

    if is_x:
        handle = author_id.lstrip("@").strip()
        if not handle or handle.lower() in _RESERVED_X_HANDLES:
            handle = ""
            for u in urls:
                m = _X_URL_HANDLE_RE.search(u)
                if m and m.group(1).lower() not in _RESERVED_X_HANDLES:
                    handle = m.group(1)
                    break
        if not handle and artist.startswith("@"):
            cand = artist.lstrip("@").strip()
            if _BARE_HANDLE_RE.match(cand) and cand.lower() not in _RESERVED_X_HANDLES:
                handle = cand
        if handle and _BARE_HANDLE_RE.match(handle):
            return {
                "platform": "x",
                "account_id": handle,
                "display_name": artist or f"@{handle}",
                "fallback_pid": pid,
                "cache_key": f"x:{handle.lower()}",
                "profile_url": f"https://x.com/{handle}",
            }
        return None

    if is_pixiv:
        uid = author_id if author_id.isdigit() else ""
        if not uid:
            for u in urls:
                m = _PIXIV_USER_URL_RE.search(u)
                if m:
                    uid = m.group(1)
                    break
        fallback_pid = pid if pid.isdigit() else ""
        if not fallback_pid:
            for u in urls:
                m = _PIXIV_ILLUST_URL_RE.search(u)
                if m:
                    fallback_pid = m.group(1)
                    break
        if uid or fallback_pid:
            key = f"pixiv:{uid}" if uid else f"pixiv:pid_{fallback_pid}"
            return {
                "platform": "pixiv",
                "account_id": uid,
                "display_name": artist or (f"UID:{uid}" if uid else f"PID:{fallback_pid}"),
                "fallback_pid": fallback_pid,
                "cache_key": key,
                "profile_url": f"https://www.pixiv.net/users/{uid}" if uid else f"https://www.pixiv.net/artworks/{fallback_pid}",
            }

    return None


def _build_client(proxy_url: str) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "timeout": 12.0,
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()
    return httpx.AsyncClient(**kwargs)


async def verify_pixiv_login(raw_cookie: str, proxy_url: str = "") -> dict[str, str]:
    """Validate a local Pixiv PHPSESSID and return account user_id + user_name."""
    sess_id = normalize_pixiv_phpsessid(raw_cookie)
    if not sess_id:
        raise RuntimeError("请先填写或登录后获取有效的 PHPSESSID")
    uid = extract_pixiv_user_id_from_sess(sess_id)
    probe_url = f"https://www.pixiv.net/users/{uid}" if uid else "https://www.pixiv.net/"

    async with _build_client(proxy_url) as client:
        resp = await client.get(
            probe_url,
            headers={"Cookie": f"PHPSESSID={sess_id}", "Referer": "https://www.pixiv.net/"},
        )
        if resp.status_code >= 400:
            raise RuntimeError(f"Pixiv 验证请求失败 (HTTP {resp.status_code})")
        csrf = extract_pixiv_csrf_token(resp.text)
        if not csrf:
            raise RuntimeError("Pixiv 登录态无效或已过期，未能提取 CSRF Token")

        user_name = ""
        if uid:
            u_resp = await client.get(
                f"https://www.pixiv.net/ajax/user/{uid}?full=0&lang=zh",
                headers={
                    "Cookie": f"PHPSESSID={sess_id}",
                    "Referer": f"https://www.pixiv.net/users/{uid}",
                    "Accept": "application/json",
                },
            )
            if u_resp.status_code == 200:
                detail = parse_pixiv_user_detail(u_resp.json())
                if detail:
                    user_name = detail.get("user_name") or ""
        return {"user_id": uid, "user_name": user_name, "phpsessid": sess_id}


async def resolve_pixiv_author_by_pid(pid: str, phpsessid: str = "", proxy_url: str = "") -> tuple[str, str]:
    """Resolve Pixiv (user_id, user_name) from an artwork PID."""
    if not pid or not pid.isdigit():
        return "", ""
    sess = normalize_pixiv_phpsessid(phpsessid)
    headers = {"Referer": f"https://www.pixiv.net/artworks/{pid}", "Accept": "application/json"}
    if sess:
        headers["Cookie"] = f"PHPSESSID={sess}"
    async with _build_client(proxy_url) as client:
        resp = await client.get(f"https://www.pixiv.net/ajax/illust/{pid}", headers=headers)
        if resp.status_code != 200:
            return "", ""
        data = resp.json()
        body = data.get("body") or {}
        if data.get("error") or not isinstance(body, dict):
            return "", ""
        return str(body.get("userId") or "").strip(), str(body.get("userName") or "").strip()


async def check_pixiv_follow(user_id: str, phpsessid: str, proxy_url: str = "") -> dict[str, Any]:
    """Query whether the currently linked Pixiv account follows target user_id."""
    sess = normalize_pixiv_phpsessid(phpsessid)
    if not sess:
        raise RuntimeError("尚未登录 Pixiv 账号")
    if not user_id or not user_id.isdigit():
        raise RuntimeError("缺少有效的 Pixiv 作者 ID")
    async with _build_client(proxy_url) as client:
        resp = await client.get(
            f"https://www.pixiv.net/ajax/user/{user_id}?full=0&lang=zh",
            headers={
                "Cookie": f"PHPSESSID={sess}",
                "Referer": f"https://www.pixiv.net/users/{user_id}",
                "Accept": "application/json",
            },
        )
        if resp.status_code in (401, 403):
            raise RuntimeError("Pixiv 登录态已过期，请重新登录")
        if resp.status_code >= 400:
            raise RuntimeError(f"Pixiv 查询失败 (HTTP {resp.status_code})")
        parsed = parse_pixiv_user_detail(resp.json())
        if parsed is None:
            raise RuntimeError("未能读取 Pixiv 关注状态，请确认 Cookie 是否有效")
        return parsed


async def set_pixiv_follow(user_id: str, follow: bool, phpsessid: str, proxy_url: str = "") -> bool:
    """Follow or unfollow a Pixiv author directly via user's PHPSESSID + CSRF token."""
    sess = normalize_pixiv_phpsessid(phpsessid)
    if not sess:
        raise RuntimeError("尚未登录 Pixiv 账号")
    if not user_id or not user_id.isdigit():
        raise RuntimeError("缺少有效的 Pixiv 作者 ID")

    async with _build_client(proxy_url) as client:
        page_resp = await client.get(
            f"https://www.pixiv.net/users/{user_id}",
            headers={"Cookie": f"PHPSESSID={sess}", "Referer": "https://www.pixiv.net/"},
        )
        csrf = extract_pixiv_csrf_token(page_resp.text)
        if not csrf:
            raise RuntimeError("Pixiv 登录态已失效，无法获取 CSRF Token")

        headers = {
            "Cookie": f"PHPSESSID={sess}",
            "x-csrf-token": csrf,
            "Origin": "https://www.pixiv.net",
            "Referer": f"https://www.pixiv.net/users/{user_id}",
            "Accept": "application/json",
        }
        if follow:
            resp = await client.post(
                "https://www.pixiv.net/bookmark_add.php",
                headers=headers,
                data={
                    "mode": "add",
                    "type": "user",
                    "user_id": user_id,
                    "tag": "",
                    "restrict": "0",
                    "format": "json",
                },
            )
        else:
            resp = await client.post(
                "https://www.pixiv.net/rpc_group_setting.php",
                headers=headers,
                data={"mode": "del", "type": "bookuser", "id": user_id},
            )

        if resp.status_code >= 400:
            raise RuntimeError(f"Pixiv 操作失败 (HTTP {resp.status_code})")
        try:
            body = resp.json()
            if isinstance(body, dict) and body.get("error"):
                raise RuntimeError(str(body.get("message") or "Pixiv 拒绝了操作"))
        except ValueError:
            pass
        return follow


def has_saved_x_profile_session() -> bool:
    """Return True when the local persistent social browser directory exists."""
    return SOCIAL_PROFILE_DIR.exists() and any(SOCIAL_PROFILE_DIR.iterdir())


def clear_x_profile_session() -> None:
    """Clear the local persistent Playwright social browser profile."""
    if SOCIAL_PROFILE_DIR.exists():
        shutil.rmtree(SOCIAL_PROFILE_DIR, ignore_errors=True)


async def _launch_persistent_social_context(pw: Any, proxy_url: str, headless: bool) -> Any:
    SOCIAL_PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    proxy_cfg = {"server": proxy_url.strip()} if proxy_url.strip() else None
    attempts = [
        ("chromium", {"channel": "chrome", "headless": headless, "proxy": proxy_cfg}),
        ("chromium", {"channel": "msedge", "headless": headless, "proxy": proxy_cfg}),
        ("firefox", {"headless": headless, "proxy": proxy_cfg}),
    ]
    errors: list[str] = []
    for eng, opts in attempts:
        clean_opts = {k: v for k, v in opts.items() if v is not None}
        try:
            launcher = getattr(pw, eng)
            return await launcher.launch_persistent_context(str(SOCIAL_PROFILE_DIR), **clean_opts)
        except Exception as exc:
            errors.append(f"{eng}: {exc}")
    raise RuntimeError("未能启动本地浏览器: " + " | ".join(errors))


async def login_via_browser(
    platform: str,
    proxy_url: str,
    wait_event: threading.Event,
    cancel_event: threading.Event,
) -> dict[str, Any]:
    """Open a visible browser for genuine user login to Pixiv or X and capture session status."""
    from playwright.async_api import async_playwright

    target_url = "https://accounts.pixiv.net/login" if platform == "pixiv" else "https://x.com/i/flow/login"
    async with async_playwright() as pw:
        ctx = await _launch_persistent_social_context(pw, proxy_url=proxy_url, headless=False)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            while not cancel_event.is_set():
                if wait_event.is_set():
                    cookies = await ctx.cookies(["https://www.pixiv.net", "https://x.com", "https://twitter.com"])
                    if platform == "pixiv":
                        sess = next((c["value"] for c in cookies if c.get("name") == "PHPSESSID" and c.get("value")), "")
                        if not sess:
                            wait_event.clear()
                            raise RuntimeError("未检测到 Pixiv PHPSESSID，请确认已完成登录")
                        verified = await verify_pixiv_login(sess, proxy_url=proxy_url)
                        return {"ok": True, "platform": "pixiv", **verified}
                    names = {c.get("name"): c.get("value") for c in cookies if c.get("value")}
                    if not (names.get("auth_token") and names.get("ct0")):
                        wait_event.clear()
                        raise RuntimeError("未检测到 X 登录 Cookie，请确认已完成登录")
                    return {"ok": True, "platform": "x", "x_logged_in": True}
                await asyncio.sleep(0.35)
            return {"ok": False, "cancelled": True}
        finally:
            await ctx.close()


_X_PROBE_JS = """
() => {
  const href = location.href || '';
  if (/\\/i\\/flow\\/login|\\login\\b/i.test(href)) return { status: 'login_required' };
  if (/\\/account\\/access/i.test(href) || document.querySelector('[id*="arkose"], iframe[src*="arkose"], iframe[src*="turnstile"]')) {
    return { status: 'challenge' };
  }
  const bodyTxt = document.body ? (document.body.innerText || '') : '';
  if (/This account doesn.?t exist|Account suspended/i.test(bodyTxt)) return { status: 'error' };
  if (document.querySelector('[data-testid$="-unfollow"]')) return { status: 'following' };
  if (document.querySelector('[data-testid$="-follow"]')) return { status: 'not_following' };
  return { status: 'loading' };
}
"""


async def x_check_or_toggle_follow(
    handle: str,
    action: str = "check",
    proxy_url: str = "",
    headless: bool = True,
) -> dict[str, Any]:
    """Use the saved persistent Playwright X browser profile to check or click Follow/Unfollow."""
    from playwright.async_api import async_playwright

    clean = (handle or "").strip().lstrip("@")
    if not clean:
        return {"state": "error", "detail": "缺少 X 账号 Handle"}

    async with async_playwright() as pw:
        ctx = await _launch_persistent_social_context(pw, proxy_url=proxy_url, headless=headless)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            await page.goto(f"https://x.com/{clean}", wait_until="domcontentloaded", timeout=25_000)
            probe: dict[str, Any] = {"status": "loading"}
            for _ in range(18):
                await asyncio.sleep(0.65)
                probe = await page.evaluate(_X_PROBE_JS)
                if probe.get("status") != "loading":
                    break

            st = probe.get("status")
            if st == "login_required":
                return {"state": "not_linked", "detail": "X 登录已失效，请重新登录"}
            if st == "challenge":
                return {"state": "need_interaction", "detail": "X 需要完成验证，请点浏览器登录后重试"}
            if st == "error":
                return {"state": "error", "detail": f"无法访问 @{clean}"}
            if action == "check":
                if st in ("following", "not_following"):
                    return {"state": st, "detail": clean}
                return {"state": "need_interaction", "detail": "加载超时"}

            if action == "follow" and st == "following":
                return {"state": "following", "detail": clean}
            if action == "unfollow" and st == "not_following":
                return {"state": "not_following", "detail": clean}

            selector = '[data-testid$="-follow"]' if action == "follow" else '[data-testid$="-unfollow"]'
            btn = page.locator(selector).first
            await btn.click(timeout=5_000)
            if action == "unfollow":
                confirm = page.locator('[data-testid="confirmationSheetConfirm"]').first
                await confirm.click(timeout=4_000)

            expected = "following" if action == "follow" else "not_following"
            for _ in range(10):
                await asyncio.sleep(0.5)
                cur = (await page.evaluate(_X_PROBE_JS)).get("status")
                if cur == expected:
                    return {"state": expected, "detail": clean}
            return {"state": "need_interaction", "detail": "未确认 X 状态更新"}
        finally:
            await ctx.close()
