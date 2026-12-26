"""Thumbnail perceptual dHash secondary visual verification for ambiguous hits."""

from __future__ import annotations

import asyncio
import io
import logging
from typing import Any

import httpx
from PIL import Image

from .engines.fast_engines import USER_AGENT, EngineHit
from .scanner import compute_dhash_from_image, hamming_distance
from .url_fetcher import infer_referer_for_url

logger = logging.getLogger(__name__)
_MAX_THUMB_BYTES = 2 * 1024 * 1024


def classify_thumbnail_match(
    orig_dhash: int,
    thumb_bytes: bytes,
    max_hamming: int = 12,
    promote_hamming: int = 8,
) -> tuple[int, bool, bool] | None:
    """
    Decode candidate thumbnail bytes, compute its 64-bit dHash, and return
    (hamming_distance, verified_promote, visual_rejected).
    Returns None if inputs are invalid or image cannot be decoded.
    """
    if orig_dhash == 0 or not thumb_bytes:
        return None
    try:
        with Image.open(io.BytesIO(thumb_bytes)) as img:
            thumb_dhash = compute_dhash_from_image(img)
    except Exception:
        return None
    if thumb_dhash == 0:
        return None
    dist = hamming_distance(orig_dhash, thumb_dhash)
    verified = dist <= promote_hamming
    rejected = dist > max_hamming
    return dist, verified, rejected


def _should_skip_verification(hits: list[EngineHit]) -> bool:
    for h in hits:
        if h.engine == "FilenameParser" and (h.similarity or 0.0) >= 95.0:
            return True
        if h.engine == "SauceNAO" and (h.similarity or 0.0) >= 85.0:
            return True
        if h.engine == "Trace.moe" and (h.similarity or 0.0) >= 90.0:
            return True
        if h.engine in ("Iqdb", "Soutubot") and (h.similarity or 0.0) >= 88.0:
            return True
    return False


async def _fetch_bytes(client: httpx.AsyncClient, url: str) -> bytes | None:
    try:
        headers: dict[str, str] = {"User-Agent": USER_AGENT}
        referer = infer_referer_for_url(url)
        if referer:
            headers["Referer"] = referer
        async with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code != 200:
                return None
            chunks: list[bytes] = []
            total = 0
            async for chunk in resp.aiter_bytes(32768):
                total += len(chunk)
                if total > _MAX_THUMB_BYTES:
                    return None
                chunks.append(chunk)
            return b"".join(chunks) if chunks else None
    except Exception as exc:
        logger.debug("Thumbnail fetch skipped for %s: %s", url, exc)
    return None


def _select_verification_candidates(
    hits: list[EngineHit],
    max_candidates: int = 6,
    max_per_engine: int = 2,
) -> list[EngineHit]:
    """Select thumbnail verification targets fairly across engines in round-robin order."""
    by_engine: dict[str, list[EngineHit]] = {}
    for h in hits:
        if h.preview_url.strip().startswith(("http://", "https://")) and (
            (h.similarity is None) or (50.0 <= h.similarity < 85.0)
        ):
            by_engine.setdefault(h.engine, []).append(h)

    queues: list[list[EngineHit]] = []
    for engine_hits in by_engine.values():
        sorted_group = sorted(
            engine_hits,
            key=lambda x: (x.similarity if x.similarity is not None else 0.0, bool(x.source_url.strip())),
            reverse=True,
        )[:max_per_engine]
        if sorted_group:
            queues.append(sorted_group)

    selected: list[EngineHit] = []
    idx = 0
    while len(selected) < max_candidates:
        added_this_round = False
        for q in queues:
            if idx < len(q):
                selected.append(q[idx])
                added_this_round = True
                if len(selected) >= max_candidates:
                    break
        if not added_this_round:
            break
        idx += 1
    return selected


async def verify_ambiguous_hits(
    orig_dhash: int,
    hits: list[EngineHit],
    proxy_url: str = "",
    max_hamming: int = 12,
    promote_hamming: int = 8,
    max_candidates: int = 6,
) -> list[EngineHit]:
    """
    For medium-confidence / ambiguous hits that include `preview_url`, fetch small
    thumbnails concurrently and compare dHash against `orig_dhash`.
    """
    if orig_dhash == 0 or not hits or _should_skip_verification(hits):
        return hits

    candidates = _select_verification_candidates(hits, max_candidates=max_candidates)
    if not candidates:
        return hits

    kwargs: dict[str, Any] = {
        "timeout": 6.0,
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()

    async with httpx.AsyncClient(**kwargs) as client:
        bodies = await asyncio.gather(
            *[_fetch_bytes(client, h.preview_url.strip()) for h in candidates],
            return_exceptions=True,
        )

    for hit, body in zip(candidates, bodies):
        if not isinstance(body, (bytes, bytearray)):
            continue
        verdict = classify_thumbnail_match(
            orig_dhash=orig_dhash,
            thumb_bytes=bytes(body),
            max_hamming=max_hamming,
            promote_hamming=promote_hamming,
        )
        if verdict is None:
            continue
        dist, verified, rejected = verdict
        hit.extra = dict(hit.extra or {})
        hit.extra["thumb_dhash_dist"] = dist
        if verified:
            hit.extra["thumb_verified"] = True
        elif rejected:
            hit.extra["visual_rejected"] = True

    return hits
