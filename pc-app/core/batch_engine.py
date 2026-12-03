"""Two-tier batch reverse-image search orchestrator with filename fast-path and resume."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

from .config import PcTracerConfig
from .engines.browser_engines import PlaywrightFallbackSearcher
from .engines.fast_engines import (
    EngineHit,
    EngineRateLimitedError,
    SauceNaoKeyPool,
    create_default_rate_limiters,
    prepare_upload_jpeg,
    search_animetrace,
    search_ascii2d,
    search_iqdb,
    search_soutubot,
    search_tracemoe,
)
from .engines.picimagesearch_adapter import search_baidu, search_copyseeker, search_ehentai
from .filename_parser import FilenameClue, enrich_filename_clue
from .scanner import ScanSummary, ScannedImage, scan_folders
from .scorer import ScoredImageResult, filename_clue_to_hit, score_image
from .store import PcTracerStore, StoredBatchItem
from .verifier import verify_ambiguous_hits

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class BatchProgress:
    stage: str
    completed: int
    total: int
    matched: int
    ambiguous: int
    ai_local: int
    unmatched: int
    current_file: str = ""
    notice: str = ""
    saucenao_exhausted: bool = False
    saucenao_alert: str = ""


ProgressCallback = Callable[[BatchProgress], None]


def compute_run_id(inputs: list[Path]) -> str:
    joined = "|".join(str(p.resolve()).lower() for p in sorted(inputs))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:16]


class BatchSearchRunner:
    """Runs Stage 0.5 (filename) -> Stage 1 (scan/dedupe) -> Stage 2A (fast) -> Stage 2B (Playwright)."""

    def __init__(self, config: PcTracerConfig, store: PcTracerStore) -> None:
        self.config = config
        self.store = store
        self._pause_requested = False
        self._cancel_requested = False
        self._rate_limiters = create_default_rate_limiters()
        self._suspended_engines: set[str] = set()
        self._saucenao_pool: SauceNaoKeyPool | None = None

    def request_pause(self) -> None:
        self._pause_requested = True

    def request_cancel(self) -> None:
        self._cancel_requested = True

    async def run(
        self,
        inputs: list[Path],
        output_dir: Path,
        on_progress: ProgressCallback | None = None,
        resume_run_id: str | None = None,
    ) -> tuple[str, list[StoredBatchItem]]:
        self._pause_requested = False
        self._cancel_requested = False
        self._suspended_engines.clear()
        self._saucenao_pool = SauceNaoKeyPool(self.config.resolved_saucenao_api_keys())

        def emit(stage: str, items: list[StoredBatchItem], current: str = "", notice: str = "") -> None:
            if on_progress is None:
                return
            done = sum(1 for x in items if x.status == "done")
            counts = {"MATCHED": 0, "AMBIGUOUS": 0, "AI_LOCAL": 0, "UNMATCHED": 0}
            for x in items:
                t = (x.scored or {}).get("tier")
                if t in counts:
                    counts[t] += 1
            sn_exhausted = ("saucenao" in self._suspended_engines) or (
                self._saucenao_pool is not None and self._saucenao_pool.all_exhausted
            )
            sn_alert = ""
            if self._saucenao_pool is not None:
                sn_alert = (
                    self._saucenao_pool.exhausted_message()
                    if sn_exhausted
                    else self._saucenao_pool.last_event
                )
            resolved_notice = notice or (sn_alert if sn_exhausted else "")
            on_progress(
                BatchProgress(
                    stage=stage,
                    completed=done,
                    total=len(items),
                    matched=counts["MATCHED"],
                    ambiguous=counts["AMBIGUOUS"],
                    ai_local=counts["AI_LOCAL"],
                    unmatched=counts["UNMATCHED"],
                    current_file=current,
                    notice=resolved_notice,
                    saucenao_exhausted=sn_exhausted,
                    saucenao_alert=sn_alert,
                )
            )

        run_id = resume_run_id or compute_run_id(inputs)
        summary: ScanSummary = await asyncio.to_thread(scan_folders, inputs)
        input_label = ", ".join(str(p) for p in inputs)
        self.store.create_or_resume_run(run_id, input_label, str(output_dir), summary.items)

        items = self.store.list_run_items(run_id)
        emit(
            "扫描完成",
            items,
            notice=f"共 {len(summary.items)} 张图（去重后 {summary.unique_count} 组，本地AI元数据 {summary.ai_local_count} 张）",
        )

        # Tier 1: Process pending representatives
        rep_pending = [it for it in items if it.duplicate_of is None and it.status != "done"]
        sem = asyncio.Semaphore(max(1, self.config.max_concurrency))

        async def _process_rep(item: StoredBatchItem) -> None:
            if self._pause_requested or self._cancel_requested:
                return
            async with sem:
                if self._pause_requested or self._cancel_requested:
                    return
                clue = FilenameClue.from_dict(item.filename_clue)
                dhash_int = int(item.dhash_hex, 16) if item.dhash_hex else 0

                # Stage 0.5: Filename fast-path (e.g. 151703767_p0.png, drawn_by_...)
                if clue.matched:
                    if self.config.enrich_filename_metadata and (
                        clue.md5 or (clue.platform == "Pixiv" and not clue.artist)
                    ):
                        clue = await enrich_filename_clue(clue, self.config.proxy_url)

                    if clue.high_confidence and self.config.skip_reverse_search_on_filename_match:
                        hit = filename_clue_to_hit(clue)
                        scored = score_image([hit], item.ai_local_note, clue)
                        hits_dicts = [hit.to_dict()]
                        scored_dict = scored.to_dict()
                        self.store.save_item_result(
                            run_id, item.file_path, "done", hits_dicts, scored_dict, clue.to_dict()
                        )
                        self.store.save_cache(item.sha256, dhash_int, hits_dicts, scored_dict)
                        return

                # Stage 1: Local AI generation metadata shortcut
                if item.ai_local_note:
                    scored = score_image([], item.ai_local_note, clue)
                    scored_dict = scored.to_dict()
                    self.store.save_item_result(run_id, item.file_path, "done", [], scored_dict)
                    self.store.save_cache(item.sha256, dhash_int, [], scored_dict)
                    return

                # Cross-batch dHash cache check
                cached = self.store.lookup_cache(item.sha256, dhash_int)
                if cached is not None:
                    self.store.save_item_result(
                        run_id, item.file_path, "done", cached.engine_hits, cached.scored
                    )
                    return

                # Tier-1 HTTP/API concurrent engines + thumbnail dHash secondary verification
                hits = await self._run_fast_engines(Path(item.file_path), clue)
                if self.config.enable_thumbnail_dhash_verify and dhash_int != 0:
                    hits = await verify_ambiguous_hits(
                        dhash_int,
                        hits,
                        proxy_url=self.config.proxy_url,
                        max_hamming=self.config.thumbnail_max_hamming,
                    )
                scored = score_image(hits, item.ai_local_note, clue)
                hits_dicts = [h.to_dict() for h in hits]
                scored_dict = scored.to_dict()
                self.store.save_item_result(
                    run_id, item.file_path, "done", hits_dicts, scored_dict, clue.to_dict()
                )
                self.store.save_cache(item.sha256, dhash_int, hits_dicts, scored_dict)

        for idx in range(0, len(rep_pending), max(1, self.config.max_concurrency)):
            if self._pause_requested or self._cancel_requested:
                break
            chunk = rep_pending[idx : idx + max(1, self.config.max_concurrency)]
            await asyncio.gather(*[_process_rep(it) for it in chunk])
            items = self.store.list_run_items(run_id)
            emit(
                "快速引擎批搜中",
                items,
                current=chunk[-1].file_name if chunk else "",
            )

        # Tier 2: Playwright fallback ONLY for unmatched / ambiguous representatives
        if (
            not self._pause_requested
            and not self._cancel_requested
            and self.config.enable_browser_fallback
            and self.config.enabled_browser_engines
        ):
            items = self.store.list_run_items(run_id)
            fallback_targets = [
                it
                for it in items
                if it.duplicate_of is None
                and it.status == "done"
                and (it.scored or {}).get("tier") in ("UNMATCHED", "AMBIGUOUS")
            ]
            if fallback_targets:
                emit("浏览器补充搜图中 (Google/Yandex)", items, notice=f"仅补搜未锁定项 {len(fallback_targets)} 张")
                try:
                    async with PlaywrightFallbackSearcher(
                        proxy_url=self.config.proxy_url,
                        headless=self.config.browser_headless,
                    ) as browser:
                        for it in fallback_targets:
                            if self._pause_requested or self._cancel_requested:
                                break
                            existing_hits = [EngineHit.from_dict(d) for d in it.engine_hits]
                            extra_hits: list[EngineHit] = []
                            p = Path(it.file_path)
                            if "google_lens" in self.config.enabled_browser_engines:
                                await self._rate_limiters["google_lens"].acquire()
                                extra_hits.extend(await browser.search_google_lens(p))
                            if "yandex" in self.config.enabled_browser_engines:
                                await self._rate_limiters["yandex"].acquire()
                                extra_hits.extend(await browser.search_yandex(p))

                            if extra_hits:
                                combined = existing_hits + extra_hits
                                clue = FilenameClue.from_dict(it.filename_clue)
                                scored = score_image(combined, it.ai_local_note, clue)
                                hits_dicts = [h.to_dict() for h in combined]
                                scored_dict = scored.to_dict()
                                dhash_int = int(it.dhash_hex, 16) if it.dhash_hex else 0
                                self.store.save_item_result(run_id, it.file_path, "done", hits_dicts, scored_dict)
                                self.store.save_cache(it.sha256, dhash_int, hits_dicts, scored_dict)
                                items = self.store.list_run_items(run_id)
                                emit("浏览器补充搜图中", items, current=it.file_name)
                except Exception as exc:
                    logger.warning("Browser fallback unavailable: %s", exc)
                    emit("浏览器补搜跳过", items, notice=f"浏览器启动失败: {exc}")

        # Propagate representative results to duplicate group members
        items = self.store.list_run_items(run_id)
        rep_by_sha = {it.sha256: it for it in items if it.duplicate_of is None and it.status == "done"}
        for it in items:
            if it.duplicate_of and it.duplicate_of in rep_by_sha:
                rep = rep_by_sha[it.duplicate_of]
                self.store.save_item_result(
                    run_id,
                    it.file_path,
                    "done",
                    rep.engine_hits,
                    rep.scored,
                    rep.filename_clue,
                )

        final_items = self.store.list_run_items(run_id)
        final_status = "paused" if self._pause_requested else ("cancelled" if self._cancel_requested else "completed")
        self.store.mark_run_status(run_id, final_status)
        emit("已完成" if final_status == "completed" else "已暂停", final_items)
        return run_id, final_items

    async def _run_fast_engines(self, image_path: Path, clue: FilenameClue) -> list[EngineHit]:
        img_bytes = await asyncio.to_thread(prepare_upload_jpeg, image_path, 1280, 86)
        hits: list[EngineHit] = []
        if clue.matched:
            hits.append(filename_clue_to_hit(clue))

        async def _call_engine(
            name: str,
            coro_factory: Callable[[], Any],
            skip_limiter: bool = False,
        ) -> list[EngineHit]:
            if name in self._suspended_engines:
                return []
            try:
                if not skip_limiter:
                    limiter = self._rate_limiters.get(name)
                    if limiter is not None:
                        await limiter.acquire()
                return await coro_factory()
            except EngineRateLimitedError as exc:
                logger.warning("Engine %s rate-limited: %s", name, exc)
                if getattr(exc, "is_daily_limit", True):
                    self._suspended_engines.add(name)
                return []
            except Exception as exc:
                logger.debug("Engine %s failed for %s: %s", name, image_path.name, exc)
                return []

        enabled = set(self.config.enabled_fast_engines)
        tasks = []
        if "saucenao" in enabled:
            pool = self._saucenao_pool or SauceNaoKeyPool(self.config.resolved_saucenao_api_keys())
            tasks.append(
                _call_engine(
                    "saucenao",
                    lambda: pool.search(img_bytes, self.config.proxy_url),
                    skip_limiter=True,
                )
            )
        if "tracemoe" in enabled:
            tasks.append(_call_engine("tracemoe", lambda: search_tracemoe(img_bytes, self.config.proxy_url)))
        if "ascii2d" in enabled:
            tasks.append(_call_engine("ascii2d", lambda: search_ascii2d(img_bytes, self.config.proxy_url)))
        if "iqdb" in enabled:
            tasks.append(_call_engine("iqdb", lambda: search_iqdb(img_bytes, self.config.proxy_url)))
        if "animetrace" in enabled:
            tasks.append(_call_engine("animetrace", lambda: search_animetrace(img_bytes, self.config.proxy_url)))
        if "soutubot" in enabled:
            tasks.append(_call_engine("soutubot", lambda: search_soutubot(img_bytes, self.config.proxy_url)))
        if "ehentai" in enabled:
            tasks.append(
                _call_engine(
                    "ehentai",
                    lambda: search_ehentai(img_bytes, self.config.proxy_url, self.config.ehentai_cookies),
                )
            )
        if "copyseeker" in enabled:
            tasks.append(_call_engine("copyseeker", lambda: search_copyseeker(img_bytes, self.config.proxy_url)))
        if "baidu" in enabled:
            tasks.append(_call_engine("baidu", lambda: search_baidu(img_bytes, self.config.proxy_url)))

        if tasks:
            gathered = await asyncio.gather(*tasks, return_exceptions=True)
            for res in gathered:
                if isinstance(res, list):
                    hits.extend(res)
        return hits
