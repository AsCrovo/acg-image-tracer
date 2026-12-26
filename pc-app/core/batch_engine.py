"""Two-tier batch reverse-image search orchestrator with filename fast-path and resume."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import math
import re
import time
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

import httpx

from .config import PcTracerConfig
from .engines.browser_engines import HumanVerifyCallback, PlaywrightFallbackSearcher
from .engines.chrome_bridge import set_cdp_batch_active
from .engines.fast_engines import (
    USER_AGENT,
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
from .filename_parser import FilenameClue, enrich_booru_post_url, enrich_filename_clue
from .scanner import ScanSummary, ScannedImage, scan_folders
from .scorer import ScoredImageResult, extract_ids_from_hit, filename_clue_to_hit, score_image
from .social_accounts import resolve_pixiv_author_by_pid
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
    run_id: str = ""
    saucenao_paused: bool = False
    saucenao_pause_remaining_sec: int = 0
    updated_items: list[StoredBatchItem] | None = None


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
        self._manual_suspended_engines: set[str] = set()
        self._engine_notices: dict[str, str] = {}
        self._saucenao_pool: SauceNaoKeyPool | None = None
        self._danbooru_cache: dict[str, dict[str, str] | None] = {}
        self._danbooru_lock = asyncio.Lock()
        self._pixiv_cache: dict[str, tuple[str, str]] = {}
        self._pixiv_lock = asyncio.Lock()
        self._http_client: httpx.AsyncClient | None = None
        self._consecutive_proxy_errors = 0
        self._network_diag_notice = ""

    async def _enrich_pixiv_hits(self, hits: list[EngineHit]) -> list[EngineHit]:
        """Resolve Pixiv artwork hits lacking artist or author_id via /ajax/illust/{pid}."""
        if not self.config.enrich_filename_metadata or not hits:
            return hits
        targets: list[str] = []
        for h in hits:
            url_l = (h.source_url or h.post_url or "").lower()
            if "pixiv.net" not in url_l:
                continue
            pid, author_id = extract_ids_from_hit(h)
            if pid and pid.isdigit() and (not h.artist.strip() or not author_id):
                if pid not in targets:
                    targets.append(pid)
                    if len(targets) >= 3:
                        break
        if not targets:
            return hits

        resolved: dict[str, tuple[str, str]] = {}
        for pid in targets:
            async with self._pixiv_lock:
                cached_hit = pid in self._pixiv_cache
                cached_val = self._pixiv_cache.get(pid, ("", ""))
            if cached_hit:
                resolved[pid] = cached_val
            else:
                pair = await resolve_pixiv_author_by_pid(
                    pid,
                    phpsessid=self.config.pixiv_phpsessid,
                    proxy_url=self.config.proxy_url,
                )
                async with self._pixiv_lock:
                    self._pixiv_cache[pid] = pair
                resolved[pid] = pair

        enriched: list[EngineHit] = []
        for h in hits:
            url_l = (h.source_url or h.post_url or "").lower()
            pid, author_id = extract_ids_from_hit(h)
            info = resolved.get(pid) if ("pixiv.net" in url_l and pid) else None
            if info and (info[0] or info[1]):
                uid, uname = info
                new_extra = dict(h.extra or {})
                if uid and not new_extra.get("author_id"):
                    new_extra["author_id"] = uid
                    new_extra.setdefault("author_url", f"https://www.pixiv.net/users/{uid}")
                enriched.append(
                    replace(
                        h,
                        artist=h.artist or uname,
                        extra=new_extra,
                    )
                )
            else:
                enriched.append(h)
        return enriched

    async def _enrich_danbooru_hits(self, hits: list[EngineHit]) -> list[EngineHit]:
        """Resolve booru hit URLs (Danbooru/Safebooru/Gelbooru/Yande.re/Konachan) into X/Pixiv sources."""
        if not self.config.enrich_filename_metadata or not hits:
            return hits
        booru_re = re.compile(
            r"https?://(?:"
            r"(?:danbooru|safebooru)\.donmai\.us/posts/\d+"
            r"|(?:www\.)?gelbooru\.com/\S*\bid=\d+"
            r"|yande\.re/post/show/\d+"
            r"|konachan\.(?:com|net)/post/show/\d+"
            r")",
            re.IGNORECASE,
        )
        targets: list[str] = []
        for h in hits:
            cand = h.source_url or h.post_url
            m = booru_re.search(cand or "")
            if m and not (h.extra or {}).get("original_source_url"):
                u = m.group(0)
                if u not in targets:
                    targets.append(u)
                    if len(targets) >= 3:
                        break
        if not targets:
            return hits

        resolved: dict[str, dict[str, str] | None] = {}
        for url in targets:
            async with self._danbooru_lock:
                cached_hit = url in self._danbooru_cache
                cached_val = self._danbooru_cache.get(url)
            if cached_hit:
                resolved[url] = cached_val
            else:
                info = await enrich_booru_post_url(url, proxy_url=self.config.proxy_url)
                async with self._danbooru_lock:
                    self._danbooru_cache[url] = info
                resolved[url] = info

        enriched_hits: list[EngineHit] = []
        for h in hits:
            cand = h.source_url or h.post_url
            m = booru_re.search(cand or "")
            info = resolved.get(m.group(0)) if m else None
            if info:
                new_extra = dict(h.extra or {})
                booru_url = info.get("post_url") or m.group(0)
                orig_url = info.get("original_source_url") or ""
                if orig_url:
                    new_extra["original_source_url"] = orig_url
                    new_extra["original_platform"] = info.get("original_platform") or ""
                    new_extra["danbooru_post_url"] = booru_url
                if info.get("pid"):
                    new_extra["pid"] = info["pid"]
                if info.get("author_id"):
                    new_extra["author_id"] = info["author_id"]
                enriched_hits.append(
                    replace(
                        h,
                        artist=h.artist or info.get("artist") or "",
                        work=h.work or info.get("work") or "",
                        character=h.character or info.get("character") or "",
                        source_url=orig_url or h.source_url,
                        post_url=booru_url,
                        extra=new_extra,
                    )
                )
            else:
                enriched_hits.append(h)
        return enriched_hits

    def set_engine_suspended(self, engine_name: str, suspended: bool) -> None:
        key = engine_name.strip().lower()
        if not key:
            return
        if suspended:
            self._manual_suspended_engines.add(key)
        else:
            self._manual_suspended_engines.discard(key)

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
        on_human_verify: HumanVerifyCallback | None = None,
        rerun_unresolved_only: bool = False,
        on_human_verify_resolved: Callable[[str], None] | None = None,
    ) -> tuple[str, list[StoredBatchItem]]:
        self._pause_requested = False
        self._cancel_requested = False
        self._suspended_engines.clear()
        self._engine_notices.clear()
        self._consecutive_proxy_errors = 0
        self._network_diag_notice = ""
        self._saucenao_pool = SauceNaoKeyPool(
            self.config.resolved_saucenao_api_keys(),
            auto_pause_on_rate_limit=self.config.saucenao_auto_pause_on_rate_limit,
            rate_limit_cooldown_sec=self.config.saucenao_rate_limit_cooldown_sec,
        )

        run_id = resume_run_id or compute_run_id(inputs)

        def emit(
            stage: str,
            items: list[StoredBatchItem],
            current: str = "",
            notice: str = "",
            updated_items: list[StoredBatchItem] | None = None,
        ) -> None:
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
            sn_manual_paused = "saucenao" in self._manual_suspended_engines
            sn_cooldown = 0
            if not sn_exhausted and self._saucenao_pool is not None:
                sn_cooldown = int(math.ceil(self._saucenao_pool.pause_remaining_sec))
            sn_paused = (not sn_exhausted) and (sn_manual_paused or sn_cooldown > 0)

            sn_alert = ""
            if sn_exhausted and self._saucenao_pool is not None:
                sn_alert = self._saucenao_pool.exhausted_message()
            elif sn_manual_paused:
                sn_alert = "⏸ 已手动停用本批 SauceNAO，其余引擎继续运行（可随时恢复）"
            elif sn_cooldown > 0:
                sn_alert = f"⏸ SauceNAO 触发速率限制，已暂时停用（约 {sn_cooldown} 秒后自动恢复），其余引擎继续运行"
            elif self._saucenao_pool is not None:
                sn_alert = self._saucenao_pool.last_event

            extra_notice = self._network_diag_notice or next(iter(self._engine_notices.values()), "")
            if notice:
                resolved_notice = notice
            elif sn_exhausted or sn_paused:
                resolved_notice = f"{sn_alert} · {extra_notice}" if extra_notice else sn_alert
            else:
                resolved_notice = extra_notice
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
                    run_id=run_id,
                    saucenao_paused=sn_paused,
                    saucenao_pause_remaining_sec=sn_cooldown,
                    updated_items=updated_items,
                )
            )

        if inputs:
            summary: ScanSummary = await asyncio.to_thread(scan_folders, inputs)
            input_label = ", ".join(str(p) for p in inputs)
            self.store.create_or_resume_run(run_id, input_label, str(output_dir), summary.items)
            scan_notice = f"共 {len(summary.items)} 张图（去重后 {summary.unique_count} 组，本地AI元数据 {summary.ai_local_count} 张）"
        else:
            if not resume_run_id:
                raise ValueError("必须提供输入路径或历史 run_id")
            scan_notice = "已加载历史批次记录"

        items = self.store.list_run_items(run_id)
        if rerun_unresolved_only:
            unresolved_paths = [
                it.file_path
                for it in items
                if it.duplicate_of is None
                and (it.status != "done" or (it.scored or {}).get("tier") in ("AMBIGUOUS", "UNMATCHED"))
            ]
            if unresolved_paths:
                self.store.reset_items_for_rerun(run_id, unresolved_paths)
                items = self.store.list_run_items(run_id)
            scan_notice = f"仅重跑疑似/未找到 {len(unresolved_paths)} 组（已确定条目保留不动）"

        items_by_path: dict[str, StoredBatchItem] = {it.file_path: it for it in items}
        dups_by_sha: dict[str, list[str]] = {}
        for it in items:
            if it.duplicate_of:
                dups_by_sha.setdefault(it.duplicate_of, []).append(it.file_path)

        already_done = [it for it in items if it.status == "done"]
        emit(
            "扫描完成",
            items,
            notice=scan_notice,
            updated_items=already_done or None,
        )

        def _commit_rep_and_dups(
            rep_item: StoredBatchItem,
            hits_dicts: list[dict[str, Any]],
            scored_dict: dict[str, Any],
            clue_dict: dict[str, Any] | None = None,
        ) -> list[StoredBatchItem]:
            updated_group: list[StoredBatchItem] = []
            resolved_clue = clue_dict if clue_dict is not None else rep_item.filename_clue
            self.store.save_item_result(
                run_id, rep_item.file_path, "done", hits_dicts, scored_dict, resolved_clue
            )
            updated_rep = replace(
                items_by_path.get(rep_item.file_path, rep_item),
                status="done",
                engine_hits=hits_dicts,
                scored=scored_dict,
                filename_clue=resolved_clue,
            )
            items_by_path[rep_item.file_path] = updated_rep
            updated_group.append(updated_rep)

            for dup_path in dups_by_sha.get(rep_item.sha256, ()):
                self.store.save_item_result(
                    run_id, dup_path, "done", hits_dicts, scored_dict, resolved_clue
                )
                dup_prev = items_by_path.get(dup_path)
                if dup_prev is not None:
                    updated_dup = replace(
                        dup_prev,
                        status="done",
                        engine_hits=hits_dicts,
                        scored=scored_dict,
                        filename_clue=resolved_clue,
                    )
                    items_by_path[dup_path] = updated_dup
                    updated_group.append(updated_dup)
            return updated_group

        # Tier 1: Process pending representatives with per-image streaming queue
        rep_pending = [it for it in items if it.duplicate_of is None and it.status != "done"]

        async def _process_rep(item: StoredBatchItem) -> list[StoredBatchItem]:
            if self._pause_requested or self._cancel_requested:
                return []
            clue = FilenameClue.from_dict(item.filename_clue)
            dhash_int = int(item.dhash_hex, 16) if item.dhash_hex else 0

            # Stage 0.5: Filename fast-path (e.g. 151703767_p0.png, drawn_by_...)
            if clue.matched:
                if self.config.enrich_filename_metadata and (
                    clue.md5 or clue.platform in ("Pixiv", "Danbooru", "Safebooru")
                ):
                    clue = await enrich_filename_clue(clue, self.config.proxy_url)

                if clue.high_confidence and self.config.skip_reverse_search_on_filename_match:
                    hit = filename_clue_to_hit(clue)
                    scored = score_image([hit], item.ai_local_note, clue)
                    hits_dicts = [hit.to_dict()]
                    scored_dict = scored.to_dict()
                    self.store.save_cache(item.sha256, dhash_int, hits_dicts, scored_dict)
                    return _commit_rep_and_dups(item, hits_dicts, scored_dict, clue.to_dict())

            # Stage 1: Local AI generation metadata shortcut
            if item.ai_local_note:
                scored = score_image([], item.ai_local_note, clue)
                scored_dict = scored.to_dict()
                self.store.save_cache(item.sha256, dhash_int, [], scored_dict)
                return _commit_rep_and_dups(item, [], scored_dict)

            # Cross-batch dHash cache check
            cached = self.store.lookup_cache(item.sha256, dhash_int)
            if cached is not None:
                return _commit_rep_and_dups(item, cached.engine_hits, cached.scored)

            # Tier-1 HTTP/API concurrent engines + thumbnail dHash secondary verification
            hits = await self._run_fast_engines(Path(item.file_path), clue)
            if self.config.enable_thumbnail_dhash_verify and dhash_int != 0:
                hits = await verify_ambiguous_hits(
                    dhash_int,
                    hits,
                    proxy_url=self.config.proxy_url,
                    max_hamming=self.config.thumbnail_max_hamming,
                )
            hits = await self._enrich_danbooru_hits(hits)
            hits = await self._enrich_pixiv_hits(hits)
            scored = score_image(hits, item.ai_local_note, clue)
            hits_dicts = [h.to_dict() for h in hits]
            scored_dict = scored.to_dict()
            self.store.save_cache(item.sha256, dhash_int, hits_dicts, scored_dict)
            return _commit_rep_and_dups(item, hits_dicts, scored_dict, clue.to_dict())

        want_live_ascii2d = bool(
            self.config.enable_browser_fallback
            and "ascii2d" in set(self.config.enabled_browser_engines)
        )
        ascii2d_queue: asyncio.Queue[StoredBatchItem | None] = asyncio.Queue()
        ascii2d_queued_paths: set[str] = set()

        def _enqueue_for_ascii2d(it: StoredBatchItem) -> None:
            if (
                want_live_ascii2d
                and it.duplicate_of is None
                and it.file_path not in ascii2d_queued_paths
                and (it.scored or {}).get("tier") in ("AMBIGUOUS", "UNMATCHED")
                and not any(h.get("engine") == "Ascii2d" for h in (it.engine_hits or []))
            ):
                ascii2d_queued_paths.add(it.file_path)
                ascii2d_queue.put_nowait(it)

        for done_it in already_done:
            _enqueue_for_ascii2d(done_it)

        async def _ascii2d_live_worker() -> None:
            if not want_live_ascii2d:
                return
            ascii2d_browser: PlaywrightFallbackSearcher | None = None
            ascii2d_browser_skipped = False
            try:
                while True:
                    item = await ascii2d_queue.get()
                    try:
                        if (
                            item is None
                            or self._pause_requested
                            or self._cancel_requested
                            or ascii2d_browser_skipped
                        ):
                            if item is None:
                                return
                            continue
                        if ascii2d_browser is None:
                            ascii2d_browser = PlaywrightFallbackSearcher(
                                proxy_url=self.config.proxy_url,
                                headless=False,
                                on_human_verify=on_human_verify,
                                launch_main_browser=False,
                                on_human_verify_resolved=on_human_verify_resolved,
                                use_system_chrome=self.config.use_system_chrome,
                                browser_executable=self.config.browser_executable,
                                profile_dir=self.config.resolved_chrome_profile_dir(),
                                prefer_existing_cdp=self.config.prefer_existing_cdp,
                                cdp_endpoint_url=self.config.cdp_endpoint_url,
                            )
                            await ascii2d_browser.__aenter__()

                        latest_item = items_by_path.get(item.file_path, item)
                        if (latest_item.scored or {}).get("tier") not in ("AMBIGUOUS", "UNMATCHED"):
                            continue
                        if any(h.get("engine") == "Ascii2d" for h in (latest_item.engine_hits or [])):
                            continue

                        await self._rate_limiters["browser_ascii2d"].acquire()
                        dhash_int = int(latest_item.dhash_hex, 16) if latest_item.dhash_hex else 0
                        a2_hits = await ascii2d_browser.search_ascii2d(
                            Path(latest_item.file_path),
                            orig_dhash=dhash_int,
                            max_hamming=self.config.thumbnail_max_hamming,
                        )
                        if a2_hits:
                            existing_hits = [EngineHit.from_dict(d) for d in latest_item.engine_hits]
                            combined = existing_hits + a2_hits
                            if self.config.enable_thumbnail_dhash_verify and dhash_int != 0:
                                combined = await verify_ambiguous_hits(
                                    dhash_int,
                                    combined,
                                    proxy_url=self.config.proxy_url,
                                    max_hamming=self.config.thumbnail_max_hamming,
                                )
                            clue = FilenameClue.from_dict(latest_item.filename_clue)
                            combined = await self._enrich_danbooru_hits(combined)
                            combined = await self._enrich_pixiv_hits(combined)
                            scored = score_image(combined, latest_item.ai_local_note, clue)
                            hits_dicts = [h.to_dict() for h in combined]
                            scored_dict = scored.to_dict()
                            self.store.save_cache(latest_item.sha256, dhash_int, hits_dicts, scored_dict)
                            newly_updated = _commit_rep_and_dups(latest_item, hits_dicts, scored_dict)
                            emit(
                                "Ascii2d 浏览器补搜中",
                                list(items_by_path.values()),
                                current=latest_item.file_name,
                                updated_items=newly_updated,
                            )
                    except EngineRateLimitedError as exc:
                        ascii2d_browser_skipped = True
                        self._engine_notices["browser_ascii2d"] = str(exc)
                    except Exception as exc:
                        logger.warning("Ascii2d live fallback error: %s", exc)
                        self._engine_notices["browser_ascii2d"] = f"Ascii2d 浏览器补搜异常: {exc}"
                        ascii2d_browser_skipped = True
                    finally:
                        ascii2d_queue.task_done()
            finally:
                if ascii2d_browser is not None:
                    await ascii2d_browser.__aexit__(None, None, None)

        client_kwargs: dict[str, Any] = {
            "timeout": 22.0,
            "follow_redirects": True,
            "headers": {"User-Agent": USER_AGENT},
            "limits": httpx.Limits(max_connections=20, max_keepalive_connections=10),
        }
        if self.config.proxy_url.strip():
            client_kwargs["proxy"] = self.config.proxy_url.strip()

        set_cdp_batch_active(True)
        try:
            async with httpx.AsyncClient(**client_kwargs) as shared_client:
                self._http_client = shared_client
                live_ascii2d_task = asyncio.create_task(_ascii2d_live_worker()) if want_live_ascii2d else None
                try:
                    if rep_pending:
                        queue: asyncio.Queue[StoredBatchItem] = asyncio.Queue()
                        for it in rep_pending:
                            queue.put_nowait(it)
                        worker_count = min(max(1, self.config.max_concurrency), len(rep_pending))

                        async def _worker() -> None:
                            while not self._pause_requested and not self._cancel_requested:
                                try:
                                    it = queue.get_nowait()
                                except asyncio.QueueEmpty:
                                    return
                                try:
                                    newly_updated = await _process_rep(it)
                                    if newly_updated:
                                        _enqueue_for_ascii2d(newly_updated[0])
                                        emit(
                                            "快速引擎批搜中",
                                            list(items_by_path.values()),
                                            current=it.file_name,
                                            updated_items=newly_updated,
                                        )
                                finally:
                                    queue.task_done()

                        await asyncio.gather(*[_worker() for _ in range(worker_count)])
                finally:
                    if live_ascii2d_task is not None:
                        await ascii2d_queue.put(None)
                        await live_ascii2d_task
                    self._http_client = None

            # Tier 2: Playwright fallback ONLY for remaining unmatched / ambiguous representatives (Google Lens / Yandex)
            other_br = [e for e in self.config.enabled_browser_engines if e != "ascii2d"]
            if (
                not self._pause_requested
                and not self._cancel_requested
                and self.config.enable_browser_fallback
                and other_br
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
                    enabled_br = set(other_br)
                    br_names = [
                        lbl
                        for key, lbl in [("google_lens", "Google"), ("yandex", "Yandex")]
                        if key in enabled_br
                    ]
                    br_stage = f"浏览器补充搜图中 ({'/'.join(br_names)})" if br_names else "浏览器补充搜图中"
                    emit(br_stage, items, notice=f"仅补搜未锁定项 {len(fallback_targets)} 张")
                    try:
                        async with PlaywrightFallbackSearcher(
                            proxy_url=self.config.proxy_url,
                            headless=self.config.browser_headless,
                            on_human_verify=on_human_verify,
                            use_system_chrome=self.config.use_system_chrome,
                            browser_executable=self.config.browser_executable,
                            profile_dir=self.config.resolved_chrome_profile_dir(),
                            prefer_existing_cdp=self.config.prefer_existing_cdp,
                            cdp_endpoint_url=self.config.cdp_endpoint_url,
                        ) as browser:
                            for it in fallback_targets:
                                if self._pause_requested or self._cancel_requested:
                                    break
                                existing_hits = [EngineHit.from_dict(d) for d in it.engine_hits]
                                extra_hits: list[EngineHit] = []
                                p = Path(it.file_path)
                                if "google_lens" in enabled_br:
                                    await self._rate_limiters["google_lens"].acquire()
                                    extra_hits.extend(await browser.search_google_lens(p))
                                if "yandex" in enabled_br:
                                    await self._rate_limiters["yandex"].acquire()
                                    extra_hits.extend(await browser.search_yandex(p))

                                if extra_hits:
                                    combined = existing_hits + extra_hits
                                    dhash_int = int(it.dhash_hex, 16) if it.dhash_hex else 0
                                    if self.config.enable_thumbnail_dhash_verify and dhash_int != 0:
                                        combined = await verify_ambiguous_hits(
                                            dhash_int,
                                            combined,
                                            proxy_url=self.config.proxy_url,
                                            max_hamming=self.config.thumbnail_max_hamming,
                                        )
                                    clue = FilenameClue.from_dict(it.filename_clue)
                                    combined = await self._enrich_danbooru_hits(combined)
                                    combined = await self._enrich_pixiv_hits(combined)
                                    scored = score_image(combined, it.ai_local_note, clue)
                                    hits_dicts = [h.to_dict() for h in combined]
                                    scored_dict = scored.to_dict()
                                    self.store.save_cache(it.sha256, dhash_int, hits_dicts, scored_dict)
                                    newly_updated = _commit_rep_and_dups(it, hits_dicts, scored_dict)
                                    emit(
                                        br_stage,
                                        list(items_by_path.values()),
                                        current=it.file_name,
                                        updated_items=newly_updated,
                                    )
                    except Exception as exc:
                        logger.warning("Browser fallback unavailable: %s", exc)
                        emit("浏览器补搜跳过", items, notice=f"浏览器启动失败: {exc}")
        finally:
            self._http_client = None
            set_cdp_batch_active(False)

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
        if clue.matched and (clue.high_confidence or clue.artist or clue.source_url):
            hits.append(filename_clue_to_hit(clue))

        shared_client = self._http_client
        had_success = False
        proxy_failures = 0
        net_failures = 0
        attempted = 0

        async def _call_engine(
            name: str,
            coro_factory: Callable[[], Any],
            skip_limiter: bool = False,
        ) -> list[EngineHit]:
            nonlocal had_success, proxy_failures, net_failures, attempted
            if name in self._suspended_engines or name in self._manual_suspended_engines:
                return []
            attempted += 1
            try:
                if not skip_limiter:
                    limiter = self._rate_limiters.get(name)
                    if limiter is not None:
                        await limiter.acquire()
                res = await coro_factory()
                had_success = True
                return res
            except EngineRateLimitedError as exc:
                had_success = True
                logger.warning("Engine %s rate-limited: %s", name, exc)
                if getattr(exc, "is_daily_limit", True):
                    self._suspended_engines.add(name)
                    if name != "saucenao":
                        self._engine_notices[name] = str(exc)
                return []
            except (httpx.ProxyError, httpx.ConnectError) as exc:
                if self.config.proxy_url.strip():
                    proxy_failures += 1
                else:
                    net_failures += 1
                logger.debug("Engine %s network/proxy error for %s: %s", name, image_path.name, exc)
                return []
            except httpx.TimeoutException as exc:
                net_failures += 1
                logger.debug("Engine %s timeout for %s: %s", name, image_path.name, exc)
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
                    lambda: pool.search(img_bytes, self.config.proxy_url, client=shared_client),
                    skip_limiter=True,
                )
            )
        if "tracemoe" in enabled:
            tasks.append(_call_engine("tracemoe", lambda: search_tracemoe(img_bytes, self.config.proxy_url, client=shared_client)))
        if "ascii2d" in enabled:
            tasks.append(_call_engine("ascii2d", lambda: search_ascii2d(img_bytes, self.config.proxy_url, client=shared_client)))
        if "iqdb" in enabled:
            tasks.append(_call_engine("iqdb", lambda: search_iqdb(img_bytes, self.config.proxy_url, client=shared_client)))
        if "animetrace" in enabled:
            tasks.append(_call_engine("animetrace", lambda: search_animetrace(img_bytes, self.config.proxy_url, client=shared_client)))
        if "soutubot" in enabled:
            tasks.append(_call_engine("soutubot", lambda: search_soutubot(img_bytes, self.config.proxy_url, client=shared_client)))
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

        if had_success:
            self._consecutive_proxy_errors = 0
            self._network_diag_notice = ""
        elif attempted >= 2 and proxy_failures >= 2 and self.config.proxy_url.strip():
            self._consecutive_proxy_errors += 1
            self._network_diag_notice = (
                f"⚠️ 无法连接代理 {self.config.proxy_url.strip()}（已连续失败 {proxy_failures} 个引擎），"
                "请检查代理软件是否启动或在设置页留空直连"
            )
        elif attempted >= 2 and net_failures >= attempted:
            self._network_diag_notice = (
                "⚠️ 当前全部快速引擎均连接失败或超时，请检查网络连接或设置页代理配置"
            )
        return hits
