"""Tier-1 HTTP/API reverse-image search engines with per-engine rate limiting."""

from __future__ import annotations

import asyncio
import base64
import io
import logging
import math
import re
import time
from collections import deque
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import httpx
from bs4 import BeautifulSoup
from PIL import Image, ImageOps

logger = logging.getLogger(__name__)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36"
)


class EngineRateLimitedError(RuntimeError):
    """Raised when an upstream search engine rejects requests due to quota/rate limits."""

    def __init__(
        self,
        message: str,
        *,
        is_daily_limit: bool = True,
        retry_after_sec: float = 0.0,
        key_label: str = "",
    ) -> None:
        super().__init__(message)
        self.is_daily_limit = is_daily_limit
        self.retry_after_sec = retry_after_sec
        self.key_label = key_label


@dataclass(slots=True)
class SauceNaoQuotaInfo:
    """Short-window (30s) and long-window (24h) remaining SauceNAO quota."""

    short_remaining: int | None = None
    long_remaining: int | None = None
    short_limit: int | None = None
    long_limit: int | None = None


def _safe_int(val: Any) -> int | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return int(val)
    except (TypeError, ValueError):
        return None


@dataclass(slots=True)
class EngineHit:
    """Unified match candidate returned by any Tier-1 or Tier-2 engine."""

    engine: str
    title: str = ""
    artist: str = ""
    work: str = ""
    character: str = ""
    similarity: float | None = None
    source_url: str = ""
    post_url: str = ""
    preview_url: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EngineHit:
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in valid})


class TokenBucketRateLimiter:
    """Async sliding-window + minimum-interval rate limiter per engine."""

    def __init__(self, min_interval_sec: float = 1.5, max_per_window: int = 0, window_sec: float = 30.0) -> None:
        self.min_interval_sec = min_interval_sec
        self.max_per_window = max_per_window
        self.window_sec = window_sec
        self._lock = asyncio.Lock()
        self._timestamps: deque[float] = deque()
        self._last_call: float = 0.0

    def _compute_wait_locked(self, now: float) -> float:
        wait_for = 0.0
        if self._last_call > 0.0:
            elapsed = now - self._last_call
            if elapsed < self.min_interval_sec:
                wait_for = max(wait_for, self.min_interval_sec - elapsed)

        if self.max_per_window > 0:
            while self._timestamps and now - self._timestamps[0] >= self.window_sec:
                self._timestamps.popleft()
            if len(self._timestamps) >= self.max_per_window:
                oldest = self._timestamps[0]
                wait_for = max(wait_for, (oldest + self.window_sec) - now + 0.1)
        return wait_for

    def _record_locked(self) -> None:
        stamp = time.monotonic()
        self._last_call = stamp
        if self.max_per_window > 0:
            self._timestamps.append(stamp)

    async def peek_wait(self) -> float:
        async with self._lock:
            return self._compute_wait_locked(time.monotonic())

    async def try_acquire(self) -> tuple[bool, float]:
        async with self._lock:
            wait_for = self._compute_wait_locked(time.monotonic())
            if wait_for <= 0.0:
                self._record_locked()
                return True, 0.0
            return False, wait_for

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                wait_for = self._compute_wait_locked(time.monotonic())
                if wait_for <= 0.0:
                    self._record_locked()
                    return

                await asyncio.sleep(wait_for)


def create_default_rate_limiters() -> dict[str, TokenBucketRateLimiter]:
    """Safe default rate limits to avoid tripping anti-bot / daily IP limits on bulk batches."""
    return {
        "saucenao": TokenBucketRateLimiter(min_interval_sec=4.0, max_per_window=4, window_sec=31.0),
        "tracemoe": TokenBucketRateLimiter(min_interval_sec=1.5),
        "ascii2d": TokenBucketRateLimiter(min_interval_sec=2.5),
        "iqdb": TokenBucketRateLimiter(min_interval_sec=2.0),
        "soutubot": TokenBucketRateLimiter(min_interval_sec=2.0),
        "animetrace": TokenBucketRateLimiter(min_interval_sec=1.5),
        "ehentai": TokenBucketRateLimiter(min_interval_sec=4.0),
        "copyseeker": TokenBucketRateLimiter(min_interval_sec=2.0),
        "baidu": TokenBucketRateLimiter(min_interval_sec=2.0),
        "google_lens": TokenBucketRateLimiter(min_interval_sec=2.5),
        "yandex": TokenBucketRateLimiter(min_interval_sec=3.0),
        "browser_ascii2d": TokenBucketRateLimiter(min_interval_sec=6.0),
    }


def prepare_upload_jpeg(image_path: Path, max_side: int = 1280, quality: int = 86) -> bytes:
    """Normalize EXIF orientation and encode a compact JPEG for fast reverse-image upload."""
    with Image.open(image_path) as img:
        normalized = ImageOps.exif_transpose(img)
        if normalized.mode not in ("RGB", "RGBA"):
            normalized = normalized.convert("RGB")
        if normalized.mode == "RGBA":
            bg = Image.new("RGB", normalized.size, (255, 255, 255))
            bg.paste(normalized, mask=normalized.split()[3])
            normalized = bg
        w, h = normalized.size
        if max(w, h) > max_side:
            scale = max_side / float(max(w, h))
            normalized = normalized.resize(
                (max(1, int(w * scale)), max(1, int(h * scale))),
                Image.Resampling.LANCZOS,
            )
        buf = io.BytesIO()
        normalized.save(buf, format="JPEG", quality=quality, optimize=True)
        return buf.getvalue()


def _make_client(proxy_url: str, timeout: float = 18.0) -> httpx.AsyncClient:
    kwargs: dict[str, Any] = {
        "timeout": timeout,
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()
    return httpx.AsyncClient(**kwargs)


def _parse_saucenao_quota(header_top: dict[str, Any]) -> SauceNaoQuotaInfo:
    return SauceNaoQuotaInfo(
        short_remaining=_safe_int(header_top.get("short_remaining")),
        long_remaining=_safe_int(header_top.get("long_remaining")),
        short_limit=_safe_int(header_top.get("short_limit")),
        long_limit=_safe_int(header_top.get("long_limit")),
    )


def _raise_saucenao_rate_limit(message: str, quota: SauceNaoQuotaInfo, raw_text: str = "") -> None:
    combined = f"{message} {raw_text}".lower()
    if (
        "daily search limit" in combined
        or "24 hours" in combined
        or (quota.long_remaining is not None and quota.long_remaining <= 0)
    ):
        raise EngineRateLimitedError(
            message or "SauceNAO 今日 24 小时搜索额度已用尽",
            is_daily_limit=True,
        )
    if (
        "30 seconds" in combined
        or "search rate too high" in combined
        or (
            quota.short_remaining is not None
            and quota.short_remaining <= 0
            and (quota.long_remaining is None or quota.long_remaining > 0)
        )
    ):
        raise EngineRateLimitedError(
            message or "SauceNAO 触发 30 秒频次限制",
            is_daily_limit=False,
            retry_after_sec=31.0,
        )
    raise EngineRateLimitedError(message or "SauceNAO 达到每日或 30 秒频次限制", is_daily_limit=True)


async def search_saucenao_with_quota(
    image_bytes: bytes,
    proxy_url: str = "",
    api_key: str = "",
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
) -> tuple[list[EngineHit], SauceNaoQuotaInfo]:
    params: dict[str, Any] = {"output_type": 2, "numres": limit}
    if api_key.strip():
        params["api_key"] = api_key.strip()

    if client is not None:
        resp = await client.post(
            "https://saucenao.com/search.php",
            params=params,
            files={"file": ("query.jpg", image_bytes, "image/jpeg")},
            timeout=20.0,
        )
    else:
        async with _make_client(proxy_url, timeout=20.0) as local_client:
            resp = await local_client.post(
                "https://saucenao.com/search.php",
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
    quota = _parse_saucenao_quota(header_top)
    hdr_msg = str(header_top.get("message") or "")

    if resp.status_code == 429 or "Daily Search Limit Exceeded" in resp.text or "Search Rate Too High" in resp.text:
        _raise_saucenao_rate_limit(hdr_msg, quota, resp.text)
    if resp.status_code >= 400:
        raise RuntimeError(f"SauceNAO HTTP {resp.status_code}")

    if int(header_top.get("status") or 0) < 0:
        msg = hdr_msg or "SauceNAO 限制"
        if "limit" in msg.lower() or "rate" in msg.lower():
            _raise_saucenao_rate_limit(msg, quota, resp.text)
        raise RuntimeError(msg)

    hits: list[EngineHit] = []
    for entry in (data.get("results") or [])[:limit]:
        hdr = entry.get("header") or {}
        body = entry.get("data") or {}
        sim = float(hdr.get("similarity") or 0.0)
        ext_urls = [str(u) for u in (body.get("ext_urls") or []) if u]
        pixiv_id = body.get("pixiv_id")
        source_url = ext_urls[0] if ext_urls else ""
        if pixiv_id and not source_url:
            source_url = f"https://www.pixiv.net/artworks/{pixiv_id}"

        author = body.get("member_name") or body.get("author_name") or body.get("creator") or ""
        if isinstance(author, list):
            author = ", ".join(str(x) for x in author)
        title = body.get("title") or body.get("material") or body.get("source") or hdr.get("index_name") or ""
        sn_extra: dict[str, Any] = {}
        raw_pid = pixiv_id or body.get("danbooru_id") or body.get("gelbooru_id") or body.get("yandere_id") or body.get("konachan_id")
        if raw_pid:
            sn_extra["pid"] = str(raw_pid)
        raw_author_id = (
            body.get("member_id")
            or body.get("author_id")
            or body.get("twitter_user_handle")
            or body.get("twitter_user_id")
        )
        if raw_author_id:
            sn_extra["author_id"] = str(raw_author_id)
        hits.append(
            EngineHit(
                engine="SauceNAO",
                title=str(title),
                artist=str(author),
                work=str(body.get("material") or ""),
                character=str(body.get("characters") or ""),
                similarity=round(sim, 1),
                source_url=source_url,
                post_url=ext_urls[1] if len(ext_urls) > 1 else source_url,
                preview_url=str(hdr.get("thumbnail") or ""),
                extra=sn_extra,
            )
        )
    return hits, quota


async def search_saucenao(
    image_bytes: bytes,
    proxy_url: str = "",
    api_key: str = "",
    limit: int = 5,
) -> list[EngineHit]:
    hits, _ = await search_saucenao_with_quota(
        image_bytes=image_bytes,
        proxy_url=proxy_url,
        api_key=api_key,
        limit=limit,
    )
    return hits


@dataclass(slots=True)
class _SauceNaoSlot:
    label: str
    api_key: str
    limiter: TokenBucketRateLimiter
    daily_exhausted: bool = False
    cooldown_until: float = 0.0
    long_remaining: int | None = None
    long_limit: int | None = None


class SauceNaoKeyPool:
    """Round-robin multi-API-key pool for SauceNAO with 30s vs 24h limit distinction."""

    def __init__(
        self,
        api_keys: list[str] | None = None,
        short_retry_wait_cap: float = 32.0,
        auto_pause_on_rate_limit: bool = False,
        rate_limit_cooldown_sec: float = 35.0,
    ) -> None:
        cleaned = [k.strip() for k in (api_keys or []) if k and k.strip()]
        cleaned = list(dict.fromkeys(cleaned))
        if cleaned:
            self._slots = [
                _SauceNaoSlot(
                    label=f"Key #{idx + 1} ({key[:4]}…)" if len(key) >= 4 else f"Key #{idx + 1}",
                    api_key=key,
                    limiter=TokenBucketRateLimiter(min_interval_sec=4.0, max_per_window=4, window_sec=31.0),
                )
                for idx, key in enumerate(cleaned)
            ]
            self._has_explicit_keys = True
        else:
            self._slots = [
                _SauceNaoSlot(
                    label="匿名IP",
                    api_key="",
                    limiter=TokenBucketRateLimiter(min_interval_sec=4.0, max_per_window=4, window_sec=31.0),
                )
            ]
            self._has_explicit_keys = False

        self.short_retry_wait_cap = short_retry_wait_cap
        self.auto_pause_on_rate_limit = auto_pause_on_rate_limit
        self.rate_limit_cooldown_sec = max(1.0, float(rate_limit_cooldown_sec))
        self._lock = asyncio.Lock()
        self._cursor = 0
        self.last_event = ""

    @property
    def total_key_count(self) -> int:
        return len(self._slots)

    @property
    def remaining_key_count(self) -> int:
        return sum(1 for s in self._slots if not s.daily_exhausted)

    @property
    def all_exhausted(self) -> bool:
        return self.remaining_key_count == 0

    @property
    def pause_remaining_sec(self) -> float:
        if self.all_exhausted:
            return 0.0
        now = time.monotonic()
        active = [s for s in self._slots if not s.daily_exhausted]
        if any(s.cooldown_until <= now for s in active):
            return 0.0
        return max(min(max(0.0, s.cooldown_until - now) for s in active), 0.0)

    @property
    def is_temporarily_paused(self) -> bool:
        return (not self.all_exhausted) and self.pause_remaining_sec > 0.0

    def exhausted_message(self) -> str:
        if self._has_explicit_keys:
            return (
                f"⚠️ SauceNAO 已配置的 {self.total_key_count} 个 API Key 今日额度均已用尽，"
                "其余图片已自动由 Ascii2d / Trace.moe / Iqdb / 浏览器补搜接管。"
            )
        return "⚠️ SauceNAO 匿名 IP 今日额度已用尽（可在设置填入免费 API Key 提升额度），已自动由其他引擎接管。"

    def quota_summary(self) -> str:
        parts = []
        for s in self._slots:
            if s.daily_exhausted:
                parts.append(f"{s.label}:已耗尽")
            elif s.long_remaining is not None:
                lim = f"/{s.long_limit}" if s.long_limit is not None else ""
                parts.append(f"{s.label}:剩{s.long_remaining}{lim}")
            else:
                parts.append(f"{s.label}:可用")
        return " | ".join(parts)

    async def _acquire_slot(self) -> tuple[_SauceNaoSlot | None, float]:
        async with self._lock:
            now = time.monotonic()
            n = len(self._slots)
            for offset in range(n):
                idx = (self._cursor + offset) % n
                slot = self._slots[idx]
                if not slot.daily_exhausted and slot.cooldown_until <= now:
                    self._cursor = (idx + 1) % n
                    return slot, 0.0

            active = [s for s in self._slots if not s.daily_exhausted]
            if not active:
                return None, 0.0
            wait_sec = min(max(0.1, s.cooldown_until - now) for s in active)
            return None, min(wait_sec, self.short_retry_wait_cap)

    async def _acquire_slot_nonblocking(self) -> tuple[_SauceNaoSlot | None, float]:
        best_short_wait = 0.0
        n = len(self._slots)
        for offset in range(n):
            idx = (self._cursor + offset) % n
            slot = self._slots[idx]
            if slot.daily_exhausted or slot.cooldown_until > time.monotonic():
                continue
            acquired, wait_for = await slot.limiter.try_acquire()
            if acquired:
                async with self._lock:
                    self._cursor = (idx + 1) % n
                return slot, 0.0
            if wait_for <= 4.5:
                if best_short_wait <= 0.0 or wait_for < best_short_wait:
                    best_short_wait = wait_for
            else:
                async with self._lock:
                    slot.cooldown_until = max(slot.cooldown_until, time.monotonic() + wait_for)
        return None, best_short_wait

    async def search(
        self,
        image_bytes: bytes,
        proxy_url: str = "",
        limit: int = 5,
        client: httpx.AsyncClient | None = None,
    ) -> list[EngineHit]:
        short_waits = 0
        tried_this_call: set[int] = set()
        while True:
            if self.auto_pause_on_rate_limit:
                slot, pacing_wait = await self._acquire_slot_nonblocking()
                if slot is None:
                    if self.all_exhausted:
                        raise EngineRateLimitedError(self.exhausted_message(), is_daily_limit=True)
                    if 0.0 < pacing_wait <= 4.5 and short_waits < 1:
                        short_waits += 1
                        await asyncio.sleep(pacing_wait)
                        continue
                    rem = max(self.pause_remaining_sec, pacing_wait, 1.0)
                    msg = (
                        f"SauceNAO 触发速率限制，已暂时停用约 {int(math.ceil(rem))} 秒"
                        "（其余引擎继续运行）"
                    )
                    async with self._lock:
                        self.last_event = msg
                    raise EngineRateLimitedError(msg, is_daily_limit=False, retry_after_sec=rem)
            else:
                slot, wait_sec = await self._acquire_slot()
                if slot is None:
                    if self.all_exhausted or wait_sec <= 0.0 or short_waits >= 2:
                        raise EngineRateLimitedError(self.exhausted_message(), is_daily_limit=True)
                    short_waits += 1
                    await asyncio.sleep(wait_sec)
                    continue
                await slot.limiter.acquire()

            try:
                sn_kwargs: dict[str, Any] = {
                    "image_bytes": image_bytes,
                    "proxy_url": proxy_url,
                    "api_key": slot.api_key,
                    "limit": limit,
                }
                if client is not None:
                    sn_kwargs["client"] = client
                hits, quota = await search_saucenao_with_quota(**sn_kwargs)
                async with self._lock:
                    if quota.long_limit is not None:
                        slot.long_limit = quota.long_limit
                    if quota.long_remaining is not None:
                        slot.long_remaining = quota.long_remaining
                        if quota.long_remaining <= 0:
                            slot.daily_exhausted = True
                            self.last_event = (
                                f"SauceNAO {slot.label} 剩余额度归零，后续将自动切换下一 Key"
                                if self.remaining_key_count > 0
                                else self.exhausted_message()
                            )
                    if (
                        self.auto_pause_on_rate_limit
                        and not slot.daily_exhausted
                        and quota.short_remaining is not None
                        and quota.short_remaining <= 0
                    ):
                        slot.cooldown_until = max(
                            slot.cooldown_until,
                            time.monotonic() + self.rate_limit_cooldown_sec,
                        )
                        self.last_event = (
                            f"SauceNAO {slot.label} 短时频次已满，"
                            f"已暂歇 {int(math.ceil(self.rate_limit_cooldown_sec))} 秒"
                        )
                return hits
            except EngineRateLimitedError as exc:
                async with self._lock:
                    if exc.is_daily_limit:
                        slot.daily_exhausted = True
                        slot.long_remaining = 0
                        self.last_event = (
                            f"SauceNAO {slot.label} 今日额度已用尽，已自动切换下一 Key"
                            if self.remaining_key_count > 0
                            else self.exhausted_message()
                        )
                    else:
                        cooldown = (
                            max(exc.retry_after_sec, self.rate_limit_cooldown_sec)
                            if self.auto_pause_on_rate_limit
                            else max(1.0, exc.retry_after_sec)
                        )
                        slot.cooldown_until = time.monotonic() + cooldown
                        self.last_event = (
                            f"SauceNAO {slot.label} 触发速率限制，已暂时停用 {int(math.ceil(cooldown))} 秒（其余引擎继续运行）"
                            if self.auto_pause_on_rate_limit
                            else f"SauceNAO {slot.label} 触发 30 秒频次限制，尝试切换或冷却"
                        )
                if self.all_exhausted:
                    raise EngineRateLimitedError(self.exhausted_message(), is_daily_limit=True) from exc
                slot_key = id(slot)
                if self.auto_pause_on_rate_limit:
                    tried_this_call.add(slot_key)
                    rem = self.pause_remaining_sec
                    if rem > 0.0:
                        raise EngineRateLimitedError(
                            self.last_event,
                            is_daily_limit=False,
                            retry_after_sec=rem,
                        ) from exc
                    if not any(
                        not s.daily_exhausted and s.cooldown_until <= time.monotonic() and id(s) not in tried_this_call
                        for s in self._slots
                    ):
                        raise EngineRateLimitedError(
                            self.last_event,
                            is_daily_limit=False,
                            retry_after_sec=self.rate_limit_cooldown_sec,
                        ) from exc
                else:
                    if slot_key in tried_this_call and not any(
                        not s.daily_exhausted and id(s) not in tried_this_call for s in self._slots
                    ):
                        if short_waits >= 1:
                            raise EngineRateLimitedError(
                                f"SauceNAO 短时冷却中: {self.last_event}",
                                is_daily_limit=False,
                                retry_after_sec=exc.retry_after_sec,
                            ) from exc
                    tried_this_call.add(slot_key)


async def search_tracemoe(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[EngineHit]:
    if client is not None:
        resp = await client.post(
            "https://api.trace.moe/search?anilistInfo",
            files={"image": ("query.jpg", image_bytes, "image/jpeg")},
            timeout=18.0,
        )
    else:
        async with _make_client(proxy_url, timeout=18.0) as local_client:
            resp = await local_client.post(
                "https://api.trace.moe/search?anilistInfo",
                files={"image": ("query.jpg", image_bytes, "image/jpeg")},
            )
    if resp.status_code == 429:
        raise EngineRateLimitedError("Trace.moe 达到请求限流")
    if resp.status_code >= 400:
        raise RuntimeError(f"Trace.moe HTTP {resp.status_code}")

    hits: list[EngineHit] = []
    for row in (resp.json().get("result") or [])[:limit]:
        anilist = row.get("anilist") or {}
        title_obj = anilist.get("title") or {}
        work = (
            title_obj.get("native")
            or title_obj.get("romaji")
            or title_obj.get("english")
            or row.get("filename", "")
        )
        ep = row.get("episode")
        mm, ss = divmod(int(row.get("from") or 0), 60)
        sim = round(float(row.get("similarity") or 0.0) * 100.0, 1)
        anilist_id = anilist.get("id")
        url = f"https://anilist.co/anime/{anilist_id}" if anilist_id else ""
        hits.append(
            EngineHit(
                engine="Trace.moe",
                title=f"{work}" + (f" EP.{ep}" if ep is not None else "") + f" ({mm:02d}:{ss:02d})",
                work=str(work),
                similarity=sim,
                source_url=url,
                post_url=url,
                preview_url=str(row.get("image") or ""),
            )
        )
    return hits


def _is_cloudflare_challenge(resp: httpx.Response) -> bool:
    cf_mitigated = str(resp.headers.get("cf-mitigated") or "").lower()
    if cf_mitigated == "challenge":
        return True
    head = (resp.text or "")[:1200]
    return "<title>Just a moment...</title>" in head or "Enable JavaScript and cookies to continue" in head


def _parse_ascii2d_html(
    html: str,
    page_url: str,
    limit: int = 5,
    mode: str = "color",
) -> list[EngineHit]:
    soup = BeautifulSoup(html, "html.parser")
    hits: list[EngineHit] = []
    for box in soup.select("div.item-box"):
        detail = box.select_one("div.detail-box")
        if detail is None:
            continue
        raw_links = (
            detail.select("h6 a[href^='http']")
            or detail.select("div.external a[href^='http']")
            or detail.select("a[href^='http']")
        )
        links = [a for a in raw_links if "ascii2d.net" not in str(a.get("href") or "").lower()]

        artist = ""
        author_url = ""
        if links:
            title = links[0].get_text(" ", strip=True)
            source_url = str(links[0].get("href") or "")
            artist = links[1].get_text(" ", strip=True) if len(links) > 1 else ""
            author_url = str(links[1].get("href") or "") if len(links) > 1 else ""
        else:
            # Handle plain-text registered details such as `登録された詳細 pixiv_illust_127222077`
            detail_text = detail.get_text(" ", strip=True)
            m_pix_reg = re.search(r"\bpixiv_illust_(\d+)\b", detail_text, re.IGNORECASE)
            m_dan_reg = re.search(r"\bdanbooru_(\d+)\b", detail_text, re.IGNORECASE)
            m_yan_reg = re.search(r"\byandere_(\d+)\b", detail_text, re.IGNORECASE)
            m_xt_reg = re.search(
                r"https?://(?:www\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})/status/(\d+)",
                detail_text,
                re.IGNORECASE,
            )
            if m_pix_reg:
                pid_num = m_pix_reg.group(1)
                source_url = f"https://www.pixiv.net/artworks/{pid_num}"
                title = f"pixiv_illust_{pid_num}"
            elif m_dan_reg:
                dan_id = m_dan_reg.group(1)
                source_url = f"https://danbooru.donmai.us/posts/{dan_id}"
                title = f"danbooru_{dan_id}"
            elif m_yan_reg:
                yan_id = m_yan_reg.group(1)
                source_url = f"https://yande.re/post/show/{yan_id}"
                title = f"yandere_{yan_id}"
            elif m_xt_reg:
                handle, status_id = m_xt_reg.group(1), m_xt_reg.group(2)
                source_url = f"https://x.com/{handle}/status/{status_id}"
                title = f"@{handle}"
                artist = handle
                author_url = f"https://x.com/{handle}"
            else:
                continue

        # Canonicalize legacy Pixiv /i/<id>, /member_illust.php?illust_id=<id>, or /en/artworks/<id>
        m_canon_pix = re.search(
            r"pixiv\.net/(?:[a-z]{2}/)?(?:artworks/|i/|member_illust\.php\?[^#]*\billust_id=)(\d+)",
            source_url,
            re.IGNORECASE,
        )
        if m_canon_pix:
            source_url = f"https://www.pixiv.net/artworks/{m_canon_pix.group(1)}"

        pid = ""
        m_pid = re.search(
            r"pixiv\.net/(?:[a-z]{2}/)?(?:artworks/|i/|member_illust\.php\?.*illust_id=)(\d+)|(?:x|twitter)\.com/[^/]+/status/(\d+)|donmai\.us/posts/(\d+)",
            source_url,
            re.IGNORECASE,
        )
        if m_pid:
            pid = next((g for g in m_pid.groups() if g), "")
        if not pid:
            m_title_pix = re.search(r"\bpixiv_illust_(\d+)\b", title, re.IGNORECASE)
            if m_title_pix:
                pid = m_title_pix.group(1)

        author_id = ""
        m_uid = re.search(
            r"pixiv\.net/(?:[a-z]{2}/)?users/(\d+)|member\.php\?[^#]*\bid=(\d+)|(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})(?:[/?#]|$)",
            author_url or source_url,
            re.IGNORECASE,
        )
        if m_uid:
            cand_id = next((g for g in m_uid.groups() if g), "")
            if cand_id and cand_id.lower() not in {"i", "home", "search", "artworks"}:
                author_id = cand_id

        img = box.select_one("div.image-box img")
        thumb = ""
        if img and img.get("src"):
            src = str(img["src"])
            thumb = f"https://ascii2d.net{src}" if src.startswith("/") else src
        a2_extra: dict[str, Any] = {"ascii2d_mode": mode, "ascii2d_rank": len(hits)}
        if pid:
            a2_extra["pid"] = pid
        if author_id:
            a2_extra["author_id"] = author_id
        if author_url:
            a2_extra["author_url"] = author_url
        hits.append(
            EngineHit(
                engine="Ascii2d",
                title=title,
                artist=artist,
                source_url=source_url,
                post_url=page_url,
                preview_url=thumb,
                extra=a2_extra,
            )
        )
        if len(hits) >= limit:
            break
    return hits


async def _run_ascii2d_on_client(
    client: httpx.AsyncClient,
    image_bytes: bytes,
    limit: int = 5,
    pass_timeout: bool = False,
) -> list[EngineHit]:
    post_kwargs: dict[str, Any] = {"files": {"file": ("query.jpg", image_bytes, "image/jpeg")}}
    if pass_timeout:
        post_kwargs["timeout"] = 22.0
    resp = await client.post("https://ascii2d.net/search/file", **post_kwargs)
    if _is_cloudflare_challenge(resp) or resp.status_code in (403, 503):
        raise EngineRateLimitedError(
            "Ascii2d 直连触发 Cloudflare 验证，遇到疑似/未找到项将自动弹出浏览器窗口供您验证并补搜",
            is_daily_limit=True,
        )
    if resp.status_code == 429:
        raise EngineRateLimitedError("Ascii2d 返回 HTTP 429 频次限制", is_daily_limit=False, retry_after_sec=20.0)
    if resp.status_code >= 400:
        raise RuntimeError(f"Ascii2d HTTP {resp.status_code}")

    color_url = str(resp.url)
    color_limit = max(2, limit // 2) if "/color/" in color_url else limit
    color_hits = _parse_ascii2d_html(resp.text, color_url, limit=color_limit, mode="color")
    merged: list[EngineHit] = []
    seen_urls: set[str] = set()
    for hit in color_hits:
        key = hit.source_url or hit.title
        if key and key not in seen_urls:
            seen_urls.add(key)
            merged.append(hit)

    if "/color/" in color_url:
        bovw_url = color_url.replace("/color/", "/bovw/")
        try:
            get_kwargs: dict[str, Any] = {"timeout": 22.0} if pass_timeout else {}
            bovw_resp = await client.get(bovw_url, **get_kwargs)
            if bovw_resp.status_code == 200 and not _is_cloudflare_challenge(bovw_resp):
                for hit in _parse_ascii2d_html(bovw_resp.text, str(bovw_resp.url), limit=limit, mode="bovw"):
                    key = hit.source_url or hit.title
                    if key and key not in seen_urls:
                        seen_urls.add(key)
                        merged.append(hit)
                        if len(merged) >= limit:
                            break
        except Exception as exc:
            logger.debug("Ascii2d bovw lookup skipped: %s", exc)
    return merged[:limit]


async def search_ascii2d(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
) -> list[EngineHit]:
    if client is not None:
        return await _run_ascii2d_on_client(client, image_bytes, limit=limit, pass_timeout=True)
    async with _make_client(proxy_url, timeout=22.0) as local_client:
        return await _run_ascii2d_on_client(local_client, image_bytes, limit=limit, pass_timeout=False)


async def search_iqdb(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 5,
    client: httpx.AsyncClient | None = None,
) -> list[EngineHit]:
    if client is not None:
        resp = await client.post(
            "https://iqdb.org/",
            files={"file": ("query.jpg", image_bytes, "image/jpeg")},
            timeout=20.0,
        )
    else:
        async with _make_client(proxy_url, timeout=20.0) as local_client:
            resp = await local_client.post(
                "https://iqdb.org/",
                files={"file": ("query.jpg", image_bytes, "image/jpeg")},
            )
    if resp.status_code >= 400:
        raise RuntimeError(f"Iqdb HTTP {resp.status_code}")

    soup = BeautifulSoup(resp.text, "html.parser")
    hits: list[EngineHit] = []
    for table in soup.select("#pages > div table"):
        hdr = table.select_one("th")
        if not hdr:
            continue
        hdr_txt = hdr.get_text(" ", strip=True)
        if "Your image" in hdr_txt or "No relevant matches" in hdr_txt:
            continue
        link = table.select_one("td.image a")
        if not link:
            continue
        href = str(link.get("href") or "")
        if href.startswith("//"):
            href = "https:" + href
        img = table.select_one("td.image img")
        thumb = str(img.get("src") or "") if img else ""
        if thumb.startswith("/"):
            thumb = "https://iqdb.org" + thumb

        sim_val: float | None = None
        for td in table.select("td"):
            txt = td.get_text(" ", strip=True)
            if "%" in txt and "similarity" in txt.lower():
                try:
                    sim_val = float(txt.split("%", 1)[0].strip().split()[-1])
                except ValueError:
                    pass
                break

        hits.append(
            EngineHit(
                engine="Iqdb",
                title=hdr_txt,
                similarity=sim_val,
                source_url=href,
                post_url=href,
                preview_url=thumb,
            )
        )
        if len(hits) >= limit:
            break
    return hits


async def search_animetrace(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[EngineHit]:
    """Query AnimeTrace character/work detection API."""
    b64 = base64.b64encode(image_bytes).decode("ascii")
    if client is not None:
        resp = await client.post(
            "https://api.animetrace.com/v1/search",
            json={"base64": b64, "is_multi": 1, "model": "pre_stable", "ai_detect": 1},
            timeout=18.0,
        )
    else:
        async with _make_client(proxy_url, timeout=18.0) as local_client:
            resp = await local_client.post(
                "https://api.animetrace.com/v1/search",
                json={"base64": b64, "is_multi": 1, "model": "pre_stable", "ai_detect": 1},
            )
    if resp.status_code >= 400:
        raise RuntimeError(f"AnimeTrace HTTP {resp.status_code}")

    payload = resp.json()
    raw_list = payload.get("data") or []
    hits: list[EngineHit] = []
    for box in raw_list:
        chars = box.get("character") or []
        for ch in chars[:limit]:
            char_name = str(ch.get("character") or "")
            work_name = str(ch.get("work") or "")
            if not char_name and not work_name:
                continue
            hits.append(
                EngineHit(
                    engine="AnimeTrace",
                    title=f"{char_name} ({work_name})" if work_name else char_name,
                    character=char_name,
                    work=work_name,
                )
            )
            if len(hits) >= limit:
                return hits
    return hits


def _extract_named_tokens(raw_list: Any) -> str:
    if not isinstance(raw_list, list):
        return ""
    names: list[str] = []
    for entry in raw_list:
        if isinstance(entry, dict):
            name = str(entry.get("name") or entry.get("japanese_name") or entry.get("romanized") or "").strip()
        else:
            name = str(entry or "").strip()
        if name and name not in names:
            names.append(name)
    return ", ".join(names)


def _parse_soutubot_payload(payload: dict[str, Any], limit: int = 4) -> list[EngineHit]:
    """Parse both Soutubot v4 (`results` + `path_segments`) and legacy flat schemas."""
    if not isinstance(payload, dict):
        return []
    raw_items = payload.get("results") or payload.get("data") or []
    if not isinstance(raw_items, list):
        return []

    hits: list[EngineHit] = []
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        segments = item.get("path_segments")
        if isinstance(segments, list) and segments:
            seg = next((s for s in segments if isinstance(s, dict)), {})
            meta = seg.get("metadata") if isinstance(seg.get("metadata"), dict) else {}
            title_obj = meta.get("title")
            if isinstance(title_obj, dict):
                title = str(
                    title_obj.get("japanese_or_alias")
                    or title_obj.get("primary")
                    or title_obj.get("romanized")
                    or ""
                ).strip()
            else:
                title = str(title_obj or "").strip()
            if not title and item.get("raw_path"):
                title = Path(str(item["raw_path"])).parent.name

            src_obj = meta.get("source") if isinstance(meta.get("source"), dict) else {}
            url = str(src_obj.get("url") or seg.get("page_url") or "").strip()
            page_url = str(seg.get("page_url") or url).strip()
            artist = _extract_named_tokens(meta.get("creators"))
            work = _extract_named_tokens(meta.get("works"))
            character = _extract_named_tokens(meta.get("characters"))
            score_val = item.get("score") if item.get("score") is not None else item.get("similarity")
            sim = round(float(score_val), 1) if score_val is not None else None
            thumb = str(item.get("previewImageUrl") or item.get("thumb") or "").strip()
            if not url and not title:
                continue
            hits.append(
                EngineHit(
                    engine="Soutubot",
                    title=title or url,
                    artist=artist,
                    work=work,
                    character=character,
                    similarity=sim,
                    source_url=url,
                    post_url=page_url,
                    preview_url=thumb,
                )
            )
        else:
            title = str(item.get("title") or item.get("name") or "").strip()
            url = str(item.get("source") or item.get("url") or "").strip()
            if not url and not title:
                continue
            sim_raw = item.get("similarity")
            hits.append(
                EngineHit(
                    engine="Soutubot",
                    title=title or url,
                    similarity=round(float(sim_raw), 1) if sim_raw is not None else None,
                    source_url=url,
                    post_url=url,
                    preview_url=str(item.get("previewImageUrl") or item.get("thumb") or "").strip(),
                )
            )
        if len(hits) >= limit:
            break
    return hits


async def search_soutubot(
    image_bytes: bytes,
    proxy_url: str = "",
    limit: int = 4,
    client: httpx.AsyncClient | None = None,
) -> list[EngineHit]:
    """Attempt Soutubot upload API gracefully; returns empty if endpoint requires browser token."""
    try:
        if client is not None:
            resp = await client.post(
                "https://soutubot.moe/api/search",
                headers={"Origin": "https://soutubot.moe", "Referer": "https://soutubot.moe/"},
                files={"file": ("query.jpg", image_bytes, "image/jpeg")},
                data={"factor": "1.2"},
                timeout=18.0,
            )
        else:
            async with _make_client(proxy_url, timeout=18.0) as local_client:
                resp = await local_client.post(
                    "https://soutubot.moe/api/search",
                    headers={"Origin": "https://soutubot.moe", "Referer": "https://soutubot.moe/"},
                    files={"file": ("query.jpg", image_bytes, "image/jpeg")},
                    data={"factor": "1.2"},
                )
        if resp.status_code != 200:
            return []
        payload = resp.json()
        return _parse_soutubot_payload(payload, limit=limit)
    except Exception as exc:
        logger.debug("Soutubot API skipped: %s", exc)
        return []
