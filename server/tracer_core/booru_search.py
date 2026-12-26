"""Deterministic anime/illustration database reverse lookup with optional outbound proxy."""

from __future__ import annotations

import hashlib
import logging
import re
import time
from typing import Any
from urllib.parse import quote

import httpx
from bs4 import BeautifulSoup

logger = logging.getLogger(__name__)

USER_AGENT = "AcgImageTracer/1.0 (+https://github.com/AsCrovo)"
_SAUCENAO_KEY_COOLDOWN_UNTIL: dict[str, float] = {}
_SAUCENAO_DAILY_COOLDOWN_SEC = 1800.0
_SAUCENAO_SHORT_COOLDOWN_SEC = 31.0


def _saucenao_key_id(key: str) -> str:
    return hashlib.sha256((key or "__anonymous__").encode("utf-8")).hexdigest()[:16]


def reset_saucenao_key_cooldowns() -> None:
    """Clear in-memory SauceNAO key cooldown tracking (mainly for tests)."""
    _SAUCENAO_KEY_COOLDOWN_UNTIL.clear()


def _client_kwargs(proxy: str | None, timeout: float = 12.0) -> dict[str, Any]:
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy:
        kwargs["proxy"] = proxy
    return kwargs


async def _request_with_fallback(
    method: str,
    url: str,
    proxy: str | None,
    timeout: float = 12.0,
    **kwargs: Any,
) -> httpx.Response:
    """Try via configured proxy first; if proxy itself refuses connection, retry direct once."""
    if proxy:
        try:
            async with httpx.AsyncClient(**_client_kwargs(proxy, timeout=timeout)) as client:
                return await client.request(method, url, **kwargs)
        except (httpx.ProxyError, httpx.ConnectError) as exc:
            logger.debug("Proxy request failed (%s), falling back to direct for %s", exc, url)
    async with httpx.AsyncClient(**_client_kwargs(None, timeout=timeout)) as client:
        return await client.request(method, url, **kwargs)


def _normalize_tag(tag: str) -> str:
    cleaned = tag.strip().lower().replace(" ", "_")
    cleaned = re.sub(r"[^a-z0-9_()\-:/]", "", cleaned)
    return cleaned


async def search_danbooru_by_tags(
    tags: list[str],
    proxy: str | None = None,
    limit: int = 6,
) -> list[dict[str, Any]]:
    """
    Query Safebooru/Danbooru JSON API using at most 2 tags per request
    (anonymous Danbooru limit is 2 tags).
    """
    norm_tags = [_normalize_tag(t) for t in tags if _normalize_tag(t)]
    if not norm_tags:
        return []

    queries: list[str] = []
    if len(norm_tags) >= 2:
        queries.append(f"{norm_tags[0]} {norm_tags[1]}")
    queries.append(norm_tags[0])

    posts: list[dict[str, Any]] = []
    for query in queries:
        for base in ("https://safebooru.donmai.us/posts.json", "https://danbooru.donmai.us/posts.json"):
            try:
                resp = await _request_with_fallback(
                    "GET",
                    base,
                    proxy=proxy,
                    timeout=10.0,
                    params={"tags": query, "limit": limit},
                )
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, list) and data:
                        posts = data
                        break
            except Exception as exc:
                logger.debug("Danbooru query %s on %s failed: %s", query, base, exc)
        if posts:
            break

    results: list[dict[str, Any]] = []
    for post in posts[:limit]:
        post_id = post.get("id")
        if not post_id:
            continue
        pixiv_id = post.get("pixiv_id")
        source = post.get("source") or ""
        if pixiv_id and not source:
            source = f"https://www.pixiv.net/artworks/{pixiv_id}"
        preview = (
            post.get("preview_file_url")
            or post.get("large_file_url")
            or post.get("file_url")
            or ""
        )
        results.append(
            {
                "engine": "Danbooru",
                "post_url": f"https://danbooru.donmai.us/posts/{post_id}",
                "source_url": source,
                "preview_url": preview,
                "artist": post.get("tag_string_artist", "").replace(" ", ", "),
                "character": post.get("tag_string_character", "").replace(" ", ", "),
                "copyright": post.get("tag_string_copyright", "").replace(" ", ", "),
                "similarity": None,
            }
        )
    return results


async def search_tracemoe(
    image_bytes: bytes,
    proxy: str | None = None,
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Query Trace.moe API for anime frame matches."""
    try:
        resp = await _request_with_fallback(
            "POST",
            "https://api.trace.moe/search?anilistInfo",
            proxy=proxy,
            timeout=15.0,
            files={"image": ("query.jpg", image_bytes, "image/jpeg")},
        )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        raw_results = payload.get("result") or []
    except Exception as exc:
        logger.debug("Trace.moe query failed: %s", exc)
        return []

    items: list[dict[str, Any]] = []
    for row in raw_results[:limit]:
        anilist = row.get("anilist") or {}
        title_obj = anilist.get("title") or {}
        title = title_obj.get("native") or title_obj.get("romaji") or title_obj.get("english") or row.get("filename", "")
        episode = row.get("episode")
        from_sec = int(row.get("from") or 0)
        mm, ss = divmod(from_sec, 60)
        anilist_id = anilist.get("id")
        source_url = f"https://anilist.co/anime/{anilist_id}" if anilist_id else ""
        items.append(
            {
                "engine": "Trace.moe",
                "title": f"{title}" + (f" EP.{episode}" if episode is not None else "") + f" ({mm:02d}:{ss:02d})",
                "similarity": round(float(row.get("similarity") or 0.0) * 100, 1),
                "source_url": source_url,
                "preview_url": row.get("image") or "",
                "video_url": row.get("video") or "",
            }
        )
    return items


async def search_saucenao_relay(
    image_bytes: bytes,
    proxy: str | None = None,
    api_key: str = "",
    api_keys: list[str] | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Relay SauceNAO search via server proxy with multi-API-key rotation and quota alerts."""
    raw_candidates: list[str] = []
    if api_keys:
        raw_candidates.extend(k.strip() for k in api_keys if k and k.strip())
    if api_key and api_key.strip():
        for part in re.split(r"[,，;\s]+", api_key.strip()):
            if part.strip():
                raw_candidates.append(part.strip())
    candidates = list(dict.fromkeys(raw_candidates)) or [""]

    now = time.monotonic()
    active_keys = [k for k in candidates if _SAUCENAO_KEY_COOLDOWN_UNTIL.get(_saucenao_key_id(k), 0.0) <= now]
    if not active_keys:
        remaining_waits = [
            max(0.0, _SAUCENAO_KEY_COOLDOWN_UNTIL.get(_saucenao_key_id(k), 0.0) - now)
            for k in candidates
        ]
        min_wait = min(remaining_waits) if remaining_waits else _SAUCENAO_DAILY_COOLDOWN_SEC
        if min_wait <= _SAUCENAO_SHORT_COOLDOWN_SEC + 1.0:
            wait_sec = max(1, int(round(min_wait)))
            return {
                "engine": "SauceNAO",
                "ok": False,
                "quota_exhausted": False,
                "rate_limited": True,
                "retry_after_sec": wait_sec,
                "error": f"SauceNAO 触发 30 秒频次限制，请约 {wait_sec} 秒后重试",
                "items": [],
            }
        return {
            "engine": "SauceNAO",
            "ok": False,
            "quota_exhausted": True,
            "error": "SauceNAO 所有 API Key 今日额度已用尽（请明天重试或补充新 Key）",
            "items": [],
        }

    last_error = ""
    saw_daily_limit = False
    saw_short_limit = False

    for key in active_keys:
        key_id = _saucenao_key_id(key)
        params: dict[str, Any] = {"output_type": 2, "numres": limit}
        if key:
            params["api_key"] = key
        try:
            resp = await _request_with_fallback(
                "POST",
                "https://saucenao.com/search.php",
                proxy=proxy,
                timeout=18.0,
                params=params,
                files={"file": ("query.jpg", image_bytes, "image/jpeg")},
            )
            data: dict[str, Any] = {}
            try:
                parsed = resp.json()
                if isinstance(parsed, dict):
                    data = parsed
            except Exception:
                data = {}

            header_top = data.get("header") if isinstance(data.get("header"), dict) else {}
            hdr_status = int(header_top.get("status") or 0)
            hdr_msg = str(header_top.get("message") or "")
            raw_long = header_top.get("long_remaining")
            long_remaining: int | None = int(raw_long) if raw_long is not None else None

            low_text = f"{hdr_msg} {resp.text}".lower()
            is_rate_or_quota = (
                resp.status_code == 429
                or "daily search limit" in low_text
                or "search rate too high" in low_text
                or (hdr_status < 0 and ("limit" in low_text or "rate" in low_text))
            )
            if is_rate_or_quota:
                is_short = (
                    ("30 seconds" in low_text or "search rate too high" in low_text)
                    and "daily search limit" not in low_text
                    and (long_remaining is None or long_remaining > 0)
                )
                if is_short:
                    saw_short_limit = True
                    cooldown = _SAUCENAO_SHORT_COOLDOWN_SEC
                else:
                    saw_daily_limit = True
                    cooldown = _SAUCENAO_DAILY_COOLDOWN_SEC
                _SAUCENAO_KEY_COOLDOWN_UNTIL[key_id] = time.monotonic() + cooldown
                last_error = hdr_msg or ("SauceNAO 30 秒频次超限" if is_short else "SauceNAO 今日额度已用尽")
                continue

            if resp.status_code != 200:
                last_error = f"HTTP {resp.status_code}"
                continue
            if hdr_status < 0:
                last_error = hdr_msg or f"SauceNAO status={hdr_status}"
                continue

            if long_remaining is not None and long_remaining <= 0:
                _SAUCENAO_KEY_COOLDOWN_UNTIL[key_id] = time.monotonic() + _SAUCENAO_DAILY_COOLDOWN_SEC

            raw_items = data.get("results") or []
            items: list[dict[str, Any]] = []
            for entry in raw_items:
                header = entry.get("header") or {}
                body = entry.get("data") or {}
                ext_urls = body.get("ext_urls") or []
                sim = float(header.get("similarity") or 0.0)
                title = (
                    body.get("title")
                    or body.get("source")
                    or body.get("material")
                    or header.get("index_name")
                    or "SauceNAO Match"
                )
                author = body.get("member_name") or body.get("author_name") or body.get("creator") or ""
                if isinstance(author, list):
                    author = ", ".join(str(x) for x in author)
                items.append(
                    {
                        "title": str(title),
                        "author": str(author),
                        "similarity": sim,
                        "thumbnail": header.get("thumbnail") or "",
                        "urls": [str(u) for u in ext_urls],
                        "index_name": header.get("index_name") or "",
                    }
                )
            res: dict[str, Any] = {"engine": "SauceNAO", "ok": True, "items": items}
            if long_remaining is not None:
                res["long_remaining"] = long_remaining
            return res
        except Exception as exc:
            last_error = str(exc)

    if saw_short_limit and not saw_daily_limit:
        return {
            "engine": "SauceNAO",
            "ok": False,
            "quota_exhausted": False,
            "rate_limited": True,
            "retry_after_sec": int(_SAUCENAO_SHORT_COOLDOWN_SEC),
            "error": "SauceNAO 触发 30 秒频次限制，请约 30 秒后重试或稍后再试",
            "items": [],
        }
    if saw_daily_limit:
        return {
            "engine": "SauceNAO",
            "ok": False,
            "quota_exhausted": True,
            "error": "SauceNAO 所有 API Key 今日额度已用尽（请明天重试或补充新 Key）",
            "items": [],
        }
    return {"engine": "SauceNAO", "ok": False, "error": last_error or "SauceNAO 查询失败", "items": []}


async def search_iqdb_relay(
    image_bytes: bytes,
    proxy: str | None = None,
    limit: int = 5,
) -> dict[str, Any]:
    """Relay IQDB HTML search via server proxy for emergency no-VPN mode."""
    try:
        resp = await _request_with_fallback(
            "POST",
            "https://iqdb.org/",
            proxy=proxy,
            timeout=18.0,
            files={"file": ("query.jpg", image_bytes, "image/jpeg")},
        )
        if resp.status_code != 200:
            return {"engine": "Iqdb", "ok": False, "error": f"HTTP {resp.status_code}", "items": []}
        soup = BeautifulSoup(resp.text, "html.parser")
        items: list[dict[str, Any]] = []
        for table in soup.select("#pages > div table"):
            header = table.select_one("th")
            if not header:
                continue
            header_text = header.get_text(" ", strip=True)
            if "Your image" in header_text or "No relevant matches" in header_text:
                continue
            link = table.select_one("td.image a")
            img = table.select_one("td.image img")
            if not link:
                continue
            href = link.get("href", "")
            if href.startswith("//"):
                href = "https:" + href
            thumb = img.get("src", "") if img else ""
            if thumb.startswith("/"):
                thumb = "https://iqdb.org" + thumb
            sim_text = ""
            for td in table.select("td"):
                txt = td.get_text(" ", strip=True)
                if "similarity" in txt:
                    sim_text = txt
                    break
            items.append(
                {
                    "title": header_text,
                    "author": "",
                    "similarity_text": sim_text,
                    "thumbnail": thumb,
                    "urls": [href] if href else [],
                }
            )
            if len(items) >= limit:
                break
        return {"engine": "Iqdb", "ok": True, "items": items}
    except Exception as exc:
        return {"engine": "Iqdb", "ok": False, "error": str(exc), "items": []}


def build_keyword_search_links(queries: list[str], ocr_ids: list[str]) -> list[dict[str, str]]:
    """Build direct clickable verification links from extracted clues."""
    links: list[dict[str, str]] = []
    for raw_id in ocr_ids[:3]:
        clean = raw_id.strip()
        if not clean:
            continue
        if clean.startswith("@"):
            handle = clean.lstrip("@")
            links.append({"label": f"X/Twitter {clean}", "url": f"https://x.com/{quote(handle)}"})
        elif clean.isdigit() and len(clean) >= 6:
            links.append({"label": f"Pixiv #{clean}", "url": f"https://www.pixiv.net/artworks/{clean}"})
    for q in queries[:3]:
        clean_q = q.strip()
        if clean_q:
            links.append({"label": f"Google: {clean_q}", "url": f"https://www.google.com/search?q={quote(clean_q)}"})
    return links
