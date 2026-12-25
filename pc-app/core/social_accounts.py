"""Pixiv & X (Twitter) local account linkage: follow status detection and one-tap follow/unfollow."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import shutil
import threading
from pathlib import Path
from typing import Any

import httpx

from .config import APP_DIR
from .engines.chrome_bridge import (
    DEFAULT_BROWSER_PROFILE_DIR,
    attach_existing_cdp_browser,
    open_unified_browser_session,
)
from .engines.fast_engines import USER_AGENT

logger = logging.getLogger(__name__)

SOCIAL_PROFILE_DIR = DEFAULT_BROWSER_PROFILE_DIR
_LEGACY_SOCIAL_PROFILE_DIR = APP_DIR / "social_browser_profile"

_PHPSESSID_PAIR_RE = re.compile(r"(?:^|[;\s])PHPSESSID=([^;\s]+)", re.IGNORECASE)
_UID_PREFIX_RE = re.compile(r"^(\d+)_")
_NEXT_DATA_SCRIPT_RE = re.compile(
    r'<script\b[^>]*\bid=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
    re.IGNORECASE | re.DOTALL,
)
_CSRF_PATTERNS = (
    re.compile(r'\\"token\\"\s*:\s*\\"([a-fA-F0-9]{32,64})\\"'),
    re.compile(r'"token"\s*:\s*"([a-fA-F0-9]{32,64})"'),
    re.compile(r"&quot;token&quot;\s*:\s*&quot;([a-fA-F0-9]{32,64})&quot;"),
    re.compile(
        r"""<input\b[^>]*\bname=["']tt["'][^>]*\bvalue=["']([a-fA-F0-9]{32,64})["']""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""<input\b[^>]*\bvalue=["']([a-fA-F0-9]{32,64})["'][^>]*\bname=["']tt["']""",
        re.IGNORECASE,
    ),
    re.compile(r"""token\s*=\s*['"]([a-fA-F0-9]{32,64})['"]"""),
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
    candidates: list[str] = [
        m.group(1).strip()
        for m in _PHPSESSID_PAIR_RE.finditer(trimmed)
        if m.group(1).strip()
    ]
    if ";" in trimmed:
        for part in trimmed.split(";"):
            clean = part.strip()
            if clean.lower().startswith("phpsessid="):
                val = clean.split("=", 1)[1].strip()
                if val and val not in candidates:
                    candidates.append(val)
    if candidates:
        for val in candidates:
            if _UID_PREFIX_RE.match(val):
                return val
        return candidates[0]
    if trimmed.lower().startswith("phpsessid="):
        return trimmed.split("=", 1)[1].strip()
    return trimmed


def select_best_pixiv_phpsessid(cookies: list[dict[str, Any]]) -> str:
    """Pick the authenticated Pixiv PHPSESSID cookie, preferring <uid>_... on .pixiv.net."""
    ranked: list[tuple[tuple[int, int], str]] = []
    for c in cookies or []:
        if c.get("name") != "PHPSESSID":
            continue
        val = str(c.get("value") or "").strip()
        if not val:
            continue
        dom = str(c.get("domain") or "").strip().lower()
        if "pixiv.net" not in dom:
            continue
        score = (
            1 if _UID_PREFIX_RE.match(val) else 0,
            1 if dom in (".pixiv.net", "www.pixiv.net", "pixiv.net") else 0,
        )
        ranked.append((score, val))
    if not ranked:
        return ""
    ranked.sort(key=lambda item: item[0], reverse=True)
    return ranked[0][1]


def extract_pixiv_user_id_from_sess(sess_id: str) -> str:
    """Extract the leading numeric user ID from a Pixiv PHPSESSID value."""
    norm = normalize_pixiv_phpsessid(sess_id)
    m = _UID_PREFIX_RE.match(norm)
    return m.group(1) if m else ""


def _extract_csrf_regex(html: str) -> str:
    if not html:
        return ""
    for pat in _CSRF_PATTERNS:
        m = pat.search(html)
        if m:
            return m.group(1)
    return ""


def parse_pixiv_page_auth_state(html: str) -> dict[str, Any]:
    """Parse Next.js __NEXT_DATA__ and CSRF token from a Pixiv HTML response."""
    if not html:
        return {"csrf_token": "", "is_logged_in": None, "user_id": "", "user_name": ""}

    m_nd = _NEXT_DATA_SCRIPT_RE.search(html)
    if m_nd:
        try:
            nd = json.loads(m_nd.group(1))
            if isinstance(nd, dict):
                pp = (nd.get("props") or {}).get("pageProps") or {}
                if not isinstance(pp, dict):
                    pp = {}
                ga = pp.get("gaUserData") or {}
                if not isinstance(ga, dict):
                    ga = {}
                raw_state = pp.get("serverSerializedPreloadedState")
                if isinstance(raw_state, str):
                    try:
                        state = json.loads(raw_state)
                    except (ValueError, TypeError):
                        state = {}
                elif isinstance(raw_state, dict):
                    state = raw_state
                else:
                    state = {}
                if not isinstance(state, dict):
                    state = {}

                api_block = state.get("api") or {}
                api_token = ""
                if isinstance(api_block, dict):
                    api_token = str(api_block.get("token") or "").strip()
                if not api_token:
                    api_token = str(state.get("token") or "").strip()

                user_data = state.get("userData") or {}
                self_user = user_data.get("self") if isinstance(user_data, dict) else None
                self_id = ""
                self_name = ""
                if isinstance(self_user, dict):
                    self_id = str(self_user.get("id") or "").strip()
                    self_name = str(self_user.get("name") or self_user.get("pixivId") or "").strip()
                if not self_id:
                    self_id = str(ga.get("userId") or "").strip()

                is_logged_in: bool | None
                if isinstance(pp.get("isLoggedIn"), bool):
                    is_logged_in = pp["isLoggedIn"]
                elif isinstance(ga.get("login"), bool):
                    is_logged_in = ga["login"]
                elif self_id:
                    is_logged_in = True
                else:
                    is_logged_in = None

                csrf = api_token or _extract_csrf_regex(html)
                return {
                    "csrf_token": csrf,
                    "is_logged_in": is_logged_in,
                    "user_id": self_id,
                    "user_name": self_name,
                }
        except (ValueError, TypeError):
            pass

    return {
        "csrf_token": _extract_csrf_regex(html),
        "is_logged_in": None,
        "user_id": "",
        "user_name": "",
    }


def extract_pixiv_csrf_token(html: str) -> str:
    """Extract the 32-hex x-csrf-token from Pixiv HTML (supports Next.js & escaped quotes)."""
    return str(parse_pixiv_page_auth_state(html).get("csrf_token") or "")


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
        "headers": {
            "User-Agent": USER_AGENT,
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
        },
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
    probe_urls = [f"https://www.pixiv.net/users/{uid}", "https://www.pixiv.net/"] if uid else ["https://www.pixiv.net/"]

    csrf = ""
    is_logged_in: bool | None = None
    page_uid = ""
    page_name = ""
    last_http_error: int | None = None

    async with _build_client(proxy_url) as client:
        for probe_url in probe_urls:
            resp = await client.get(
                probe_url,
                headers={"Cookie": f"PHPSESSID={sess_id}", "Referer": "https://www.pixiv.net/"},
            )
            if resp.status_code >= 400:
                last_http_error = resp.status_code
                continue
            state = parse_pixiv_page_auth_state(resp.text)
            if state.get("is_logged_in") is False:
                raise RuntimeError("Pixiv 登录态无效或已过期，请重新登录")
            cand_csrf = str(state.get("csrf_token") or "").strip()
            if cand_csrf:
                csrf = cand_csrf
                is_logged_in = state.get("is_logged_in")
                page_uid = str(state.get("user_id") or "").strip()
                page_name = str(state.get("user_name") or "").strip()
                break

        if not csrf:
            if last_http_error is not None:
                raise RuntimeError(f"Pixiv 验证请求失败 (HTTP {last_http_error})")
            raise RuntimeError("Pixiv 登录态无效或已过期，未能提取 CSRF Token")

        resolved_uid = uid or page_uid
        user_name = page_name
        if resolved_uid and (is_logged_in is not True or not user_name):
            u_resp = await client.get(
                f"https://www.pixiv.net/ajax/user/{resolved_uid}?full=0&lang=zh",
                headers={
                    "Cookie": f"PHPSESSID={sess_id}",
                    "Referer": f"https://www.pixiv.net/users/{resolved_uid}",
                    "Accept": "application/json",
                },
            )
            if u_resp.status_code in (401, 403):
                raise RuntimeError("Pixiv 登录态无效或已过期，请重新登录")
            if u_resp.status_code == 200 and not user_name:
                detail = parse_pixiv_user_detail(u_resp.json())
                if detail:
                    user_name = detail.get("user_name") or ""
        elif not resolved_uid and is_logged_in is not True:
            e_resp = await client.get(
                "https://www.pixiv.net/ajax/user/extra",
                headers={
                    "Cookie": f"PHPSESSID={sess_id}",
                    "Referer": "https://www.pixiv.net/",
                    "Accept": "application/json",
                },
            )
            if e_resp.status_code in (401, 403):
                raise RuntimeError("Pixiv 登录态无效或已过期，请重新登录")

        return {"user_id": resolved_uid, "user_name": user_name, "phpsessid": sess_id}


async def resolve_pixiv_author_by_pid(pid: str, phpsessid: str = "", proxy_url: str = "") -> tuple[str, str]:
    """Resolve Pixiv (user_id, user_name) from an artwork PID."""
    if not pid or not pid.isdigit():
        return "", ""
    sess = normalize_pixiv_phpsessid(phpsessid)
    headers = {"Referer": f"https://www.pixiv.net/artworks/{pid}", "Accept": "application/json"}
    if sess:
        headers["Cookie"] = f"PHPSESSID={sess}"
    try:
        async with _build_client(proxy_url) as client:
            resp = await client.get(f"https://www.pixiv.net/ajax/illust/{pid}", headers=headers)
            if resp.status_code != 200:
                return "", ""
            data = resp.json()
            body = data.get("body") or {}
            if data.get("error") or not isinstance(body, dict):
                return "", ""
            return str(body.get("userId") or "").strip(), str(body.get("userName") or "").strip()
    except Exception as exc:
        logger.debug("resolve_pixiv_author_by_pid failed for %s: %s", pid, exc)
        return "", ""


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
        csrf = ""
        for probe_url in (f"https://www.pixiv.net/users/{user_id}", "https://www.pixiv.net/"):
            page_resp = await client.get(
                probe_url,
                headers={"Cookie": f"PHPSESSID={sess}", "Referer": "https://www.pixiv.net/"},
            )
            if page_resp.status_code >= 400:
                continue
            state = parse_pixiv_page_auth_state(page_resp.text)
            if state.get("is_logged_in") is False:
                raise RuntimeError("Pixiv 登录态已失效，请重新登录")
            cand_csrf = str(state.get("csrf_token") or "").strip()
            if cand_csrf:
                csrf = cand_csrf
                break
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

        final_url = str(resp.url).lower()
        if "return_to=" in final_url or "accounts.pixiv.net/login" in final_url:
            raise RuntimeError("Pixiv 登录态已失效，请重新登录")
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
    """Return True when a local persistent browser profile directory (unified or legacy) exists."""
    for d in (SOCIAL_PROFILE_DIR, _LEGACY_SOCIAL_PROFILE_DIR):
        if d.exists() and any(d.iterdir()):
            return True
    return False


def clear_x_profile_session() -> None:
    """Clear only legacy isolated social profile; preserve unified browser_profile for Pixiv/Ascii2d."""
    if _LEGACY_SOCIAL_PROFILE_DIR.exists():
        shutil.rmtree(_LEGACY_SOCIAL_PROFILE_DIR, ignore_errors=True)


async def _launch_persistent_social_context(
    pw: Any,
    proxy_url: str,
    headless: bool,
    profile_dir: Path | str | None = None,
) -> Any:
    target_dir = Path(profile_dir).expanduser() if profile_dir else SOCIAL_PROFILE_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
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
            return await launcher.launch_persistent_context(str(target_dir), **clean_opts)
        except Exception as exc:
            errors.append(f"{eng}: {exc}")
    raise RuntimeError("未能启动本地浏览器: " + " | ".join(errors))


_SOCIAL_COOKIE_URLS = [
    "https://www.pixiv.net",
    "https://accounts.pixiv.net",
    "https://x.com",
    "https://twitter.com",
]


async def _try_extract_social_login_from_cookies(
    platform: str,
    cookies: list[dict[str, Any]],
    proxy_url: str,
) -> dict[str, Any] | None:
    """Check whether cookies already contain valid login credentials for the platform."""
    if platform == "pixiv":
        sess = select_best_pixiv_phpsessid(cookies)
        if not sess:
            return None
        try:
            verified = await verify_pixiv_login(sess, proxy_url=proxy_url)
            return {"ok": True, "platform": "pixiv", **verified}
        except Exception:
            return None
    names = {c.get("name"): c.get("value") for c in cookies if c.get("value")}
    if names.get("auth_token") and names.get("ct0"):
        return {"ok": True, "platform": "x", "x_logged_in": True}
    return None


async def login_via_browser(
    platform: str,
    proxy_url: str,
    wait_event: threading.Event,
    cancel_event: threading.Event,
    *,
    prefer_existing_cdp: bool = True,
    cdp_endpoint_url: str = "",
    browser_executable: str = "",
    profile_dir: Path | str | None = None,
    use_system_chrome: bool = True,
) -> dict[str, Any]:
    """Reuse existing Chrome/Edge CDP (or unified profile) to capture Pixiv or X login session.

    When attached to an existing browser:
    - Inspects ``context.cookies()`` first; if valid login cookies already exist, returns immediately
      without even opening a tab.
    - Otherwise opens a single tab we own, and closes ONLY that tab when done (never closing the
      user's browser or affecting existing tabs).
    """
    from playwright.async_api import async_playwright

    target_url = "https://accounts.pixiv.net/login" if platform == "pixiv" else "https://x.com/i/flow/login"
    resolved_profile = Path(profile_dir).expanduser() if profile_dir else SOCIAL_PROFILE_DIR

    async with async_playwright() as pw:
        bridge = None
        fallback_ctx = None
        try:
            if prefer_existing_cdp or use_system_chrome:
                try:
                    bridge = await open_unified_browser_session(
                        pw,
                        profile_dir=resolved_profile,
                        proxy_url=proxy_url,
                        executable=browser_executable,
                        start_url="",
                        prefer_existing_cdp=prefer_existing_cdp,
                        cdp_endpoint_url=cdp_endpoint_url,
                        create_new_tab=False,
                        allow_managed_fallback=use_system_chrome,
                    )
                except Exception as exc:
                    logger.debug("统一浏览器会话启动失败，回退至 Playwright persistent context: %s", exc)
                    bridge = None

            if bridge is not None:
                # 1) Fast path: check existing cookies before even opening a login tab
                existing_cookies = await bridge.context.cookies(_SOCIAL_COOKIE_URLS)
                reused = await _try_extract_social_login_from_cookies(platform, existing_cookies, proxy_url)
                if reused is not None:
                    reused["reused_existing"] = True
                    reused["source"] = bridge.source
                    return reused

                # 2) Need interactive login: open our own tab (never hijack user's active tab)
                if bridge.page is None or bridge.attached_external:
                    page = await bridge.context.new_page()
                    bridge.page = page
                    bridge.owned_page = True
                else:
                    page = bridge.page
                await page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
                try:
                    await page.bring_to_front()
                except Exception:
                    pass

                while not cancel_event.is_set():
                    if wait_event.is_set():
                        cookies = await bridge.context.cookies(_SOCIAL_COOKIE_URLS)
                        if platform == "pixiv":
                            sess = select_best_pixiv_phpsessid(cookies)
                            if not sess:
                                wait_event.clear()
                                raise RuntimeError(
                                    "未检测到已登录的 Pixiv PHPSESSID，请确认浏览器已完成登录并进入 pixiv.net 后再点击保存"
                                )
                            verified = await verify_pixiv_login(sess, proxy_url=proxy_url)
                            return {"ok": True, "platform": "pixiv", "source": bridge.source, **verified}
                        names = {c.get("name"): c.get("value") for c in cookies if c.get("value")}
                        if not (names.get("auth_token") and names.get("ct0")):
                            wait_event.clear()
                            raise RuntimeError("未检测到 X 登录 Cookie，请确认已完成登录")
                        return {"ok": True, "platform": "x", "x_logged_in": True, "source": bridge.source}
                    await asyncio.sleep(0.35)
                return {"ok": False, "cancelled": True}

            # Fallback when no Chrome/Edge CDP or executable is available (e.g. Playwright Firefox only)
            fallback_ctx = await _launch_persistent_social_context(
                pw, proxy_url=proxy_url, headless=False, profile_dir=resolved_profile
            )
            page = fallback_ctx.pages[0] if fallback_ctx.pages else await fallback_ctx.new_page()
            await page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            while not cancel_event.is_set():
                if wait_event.is_set():
                    cookies = await fallback_ctx.cookies(_SOCIAL_COOKIE_URLS)
                    if platform == "pixiv":
                        sess = select_best_pixiv_phpsessid(cookies)
                        if not sess:
                            wait_event.clear()
                            raise RuntimeError(
                                "未检测到已登录的 Pixiv PHPSESSID，请确认浏览器已完成登录并进入 pixiv.net 后再点击保存"
                            )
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
            if bridge is not None:
                await bridge.close_session()
            if fallback_ctx is not None:
                await fallback_ctx.close()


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
    *,
    prefer_existing_cdp: bool = True,
    cdp_endpoint_url: str = "",
    browser_executable: str = "",
    profile_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Check or toggle X Follow/Unfollow via existing CDP browser (own tab only) or unified profile."""
    from playwright.async_api import async_playwright

    clean = (handle or "").strip().lstrip("@")
    if not clean:
        return {"state": "error", "detail": "缺少 X 账号 Handle"}

    resolved_profile = Path(profile_dir).expanduser() if profile_dir else SOCIAL_PROFILE_DIR

    async with async_playwright() as pw:
        bridge = None
        fallback_ctx = None
        try:
            if prefer_existing_cdp:
                bridge = await attach_existing_cdp_browser(
                    pw,
                    explicit_endpoint=cdp_endpoint_url,
                    create_new_tab=True,
                    start_url=f"https://x.com/{clean}",
                    profile_dir=resolved_profile,
                )
            if bridge is not None:
                page = bridge.page
            else:
                fallback_ctx = await _launch_persistent_social_context(
                    pw, proxy_url=proxy_url, headless=headless, profile_dir=resolved_profile
                )
                page = fallback_ctx.pages[0] if fallback_ctx.pages else await fallback_ctx.new_page()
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
            if bridge is not None:
                await bridge.close_session()
            if fallback_ctx is not None:
                await fallback_ctx.close()
