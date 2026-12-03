"""PicImageSearch adapter integrating E-Hentai, Copyseeker, and Baidu reverse search."""

from __future__ import annotations

import logging
from urllib.parse import urlparse

from .fast_engines import USER_AGENT, EngineHit

logger = logging.getLogger(__name__)


def _picimagesearch_available() -> bool:
    try:
        import PicImageSearch  # noqa: F401
        return True
    except ImportError:
        return False


def _normalize_ehentai_items(items: list, limit: int = 5) -> list[EngineHit]:
    hits: list[EngineHit] = []
    for it in (items or [])[:limit]:
        url = str(getattr(it, "url", "") or "").strip()
        title = str(getattr(it, "title", "") or "").strip()
        if not url and not title:
            continue
        tags = [str(t) for t in (getattr(it, "tags", None) or []) if t]
        hits.append(
            EngineHit(
                engine="EHentai",
                title=title or "E-Hentai Gallery",
                work=str(getattr(it, "type", "") or ""),
                source_url=url,
                post_url=url,
                preview_url=str(getattr(it, "thumbnail", "") or ""),
                extra={"tags": tags, "date": str(getattr(it, "date", "") or "")},
            )
        )
    return hits


def _normalize_copyseeker_items(resp: object, limit: int = 5) -> list[EngineHit]:
    guess = str(getattr(resp, "best_guess_label", "") or "").strip()
    raw_items = getattr(resp, "raw", None) or []
    hits: list[EngineHit] = []
    for it in raw_items[:limit]:
        url = str(getattr(it, "url", "") or "").strip()
        title = str(getattr(it, "title", "") or "").strip()
        if not url and not title:
            continue
        domain = urlparse(url).netloc if url else ""
        hits.append(
            EngineHit(
                engine="Copyseeker",
                title=title or domain or "Copyseeker Match",
                work=guess or domain,
                source_url=url,
                post_url=str(getattr(resp, "url", "") or url),
                preview_url=str(getattr(it, "thumbnail", "") or ""),
            )
        )
    return hits


def _normalize_baidu_items(resp: object, limit: int = 5) -> list[EngineHit]:
    combined = list(getattr(resp, "exact_matches", None) or []) + list(getattr(resp, "raw", None) or [])
    hits: list[EngineHit] = []
    seen: set[str] = set()
    for it in combined:
        url = str(getattr(it, "url", "") or "").strip()
        title = str(getattr(it, "title", "") or "").strip()
        thumb = str(getattr(it, "thumbnail", "") or "").strip()
        key = url or thumb or title
        if not key or key in seen:
            continue
        seen.add(key)
        domain = urlparse(url).netloc if url else ""
        hits.append(
            EngineHit(
                engine="Baidu",
                title=title or domain or "百度识图结果",
                work=domain,
                source_url=url,
                post_url=str(getattr(resp, "url", "") or url),
                preview_url=thumb,
            )
        )
        if len(hits) >= limit:
            break
    return hits


async def search_ehentai(
    image_bytes: bytes,
    proxy_url: str = "",
    cookies: str = "",
    limit: int = 5,
) -> list[EngineHit]:
    if not _picimagesearch_available():
        return []
    from PicImageSearch import EHentai, Network

    try:
        async with Network(
            proxies=proxy_url.strip() or None,
            cookies=cookies.strip() or None,
            headers={"User-Agent": USER_AGENT},
            timeout=22.0,
        ) as client:
            engine = EHentai(client=client)
            resp = await engine.search(file=image_bytes)
        return _normalize_ehentai_items(getattr(resp, "raw", None) or [], limit=limit)
    except Exception as exc:
        logger.debug("EHentai search failed: %s", exc)
        return []


async def search_copyseeker(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 5,
) -> list[EngineHit]:
    if not _picimagesearch_available():
        return []
    from PicImageSearch import Copyseeker, Network

    try:
        async with Network(
            proxies=proxy_url.strip() or None,
            headers={"User-Agent": USER_AGENT},
            timeout=22.0,
        ) as client:
            engine = Copyseeker(client=client)
            resp = await engine.search(file=image_bytes)
        return _normalize_copyseeker_items(resp, limit=limit)
    except Exception as exc:
        logger.debug("Copyseeker search failed: %s", exc)
        return []


async def search_baidu(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 5,
) -> list[EngineHit]:
    if not _picimagesearch_available():
        return []
    from PicImageSearch import BaiDu, Network

    try:
        async with Network(
            proxies=proxy_url.strip() or None,
            headers={"User-Agent": USER_AGENT},
            timeout=22.0,
        ) as client:
            engine = BaiDu(client=client)
            resp = await engine.search(file=image_bytes)
        return _normalize_baidu_items(resp, limit=limit)
    except Exception as exc:
        logger.debug("Baidu search failed: %s", exc)
        return []
