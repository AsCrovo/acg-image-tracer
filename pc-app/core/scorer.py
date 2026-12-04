"""Deterministic confidence scoring and tier classification for search hits."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .engines.fast_engines import EngineHit
from .filename_parser import FilenameClue

_PIXIV_URL_RE = re.compile(r"pixiv\.net/(?:[a-z]{2}/)?(?:artworks/|i/|member_illust\.php\?.*illust_id=)(\d+)", re.IGNORECASE)
_PIXIV_USER_URL_RE = re.compile(r"pixiv\.net/(?:[a-z]{2}/)?(?:users/|member\.php\?[^#]*\bid=)(\d+)", re.IGNORECASE)
_TWITTER_URL_RE = re.compile(r"(?:twitter|x)\.com/([^/]+)/status/(\d+)", re.IGNORECASE)
_TWITTER_PROFILE_RE = re.compile(r"(?:twitter|x)\.com/([A-Za-z0-9_]{1,30})(?:[/?#]|$)", re.IGNORECASE)
_DANBOORU_URL_RE = re.compile(r"(?:danbooru|safebooru)\.donmai\.us/posts/(\d+)", re.IGNORECASE)
_BOORU_SHOW_URL_RE = re.compile(r"(?:yande\.re|konachan\.(?:com|net))/post/show/(\d+)|gelbooru\.com/index\.php\?[^#]*\bid=(\d+)", re.IGNORECASE)


@dataclass(slots=True)
class ScoredImageResult:
    """Unified classification & best metadata extracted from all hits."""

    tier: str  # "MATCHED" | "AMBIGUOUS" | "AI_LOCAL" | "UNMATCHED"
    reason: str = ""
    best_engine: str = ""
    best_similarity: float | None = None
    best_artist: str = ""
    best_work: str = ""
    best_character: str = ""
    best_title: str = ""
    best_source_url: str = ""
    best_pid: str = ""
    best_author_id: str = ""
    best_original_source_url: str = ""
    best_booru_url: str = ""
    tags: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> ScoredImageResult:
        if not data:
            return cls(tier="UNMATCHED")
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in valid})


def _canonical_artwork_key(url: str) -> str:
    if not url:
        return ""
    m = _PIXIV_URL_RE.search(url)
    if m:
        return f"pixiv:{m.group(1)}"
    m = _TWITTER_URL_RE.search(url)
    if m:
        return f"twitter:{m.group(2)}"
    m = _DANBOORU_URL_RE.search(url)
    if m:
        return f"danbooru:{m.group(1)}"
    return url.split("?", 1)[0].rstrip("/").lower()


def _hit_priority_score(hit: EngineHit) -> float:
    if hit.engine == "FilenameParser":
        return 1000.0 if (hit.similarity or 0.0) >= 95.0 else 10.0
    sim = hit.similarity if hit.similarity is not None else 0.0
    base = sim
    if hit.engine == "SauceNAO":
        base += 15.0
    elif hit.engine == "Trace.moe":
        base += 12.0
    elif hit.engine == "Iqdb":
        base += 10.0
    elif hit.engine == "EHentai":
        base += 55.0
    elif hit.engine == "Ascii2d" and (
        "pixiv.net" in hit.source_url or "x.com/" in hit.source_url or "twitter.com/" in hit.source_url
    ):
        base += 72.0
    elif hit.engine in ("GoogleLens", "Yandex", "Copyseeker"):
        base += 45.0
    elif hit.engine in ("AnimeTrace", "Baidu"):
        base += 40.0
    if hit.extra.get("thumb_verified") is True:
        base += 20.0
    if hit.source_url:
        base += 5.0
    return base


def extract_ids_from_hit(hit: EngineHit) -> tuple[str, str]:
    """Extract (pid, author_id) from hit.extra and URL fields."""
    extra = hit.extra or {}
    pid = str(extra.get("pid") or "").strip()
    author_id = str(extra.get("author_id") or "").strip()
    urls = [
        str(extra.get("original_source_url") or ""),
        hit.source_url,
        hit.post_url,
        str(extra.get("author_url") or ""),
    ]
    for url in urls:
        if not url:
            continue
        if not pid:
            m = _PIXIV_URL_RE.search(url)
            if m:
                pid = m.group(1)
            else:
                mt = _TWITTER_URL_RE.search(url)
                if mt:
                    pid = mt.group(2)
                else:
                    md = _DANBOORU_URL_RE.search(url)
                    if md:
                        pid = md.group(1)
                    else:
                        mb = _BOORU_SHOW_URL_RE.search(url)
                        if mb:
                            pid = next((g for g in mb.groups() if g), "")
        if not author_id:
            mu = _PIXIV_USER_URL_RE.search(url)
            if mu:
                author_id = mu.group(1)
            else:
                mt = _TWITTER_URL_RE.search(url)
                if mt and mt.group(1).lower() != "i":
                    author_id = mt.group(1)
                else:
                    mp = _TWITTER_PROFILE_RE.search(url)
                    if mp and mp.group(1).lower() not in {"i", "home", "search"}:
                        author_id = mp.group(1)
    return pid, author_id


def filename_clue_to_hit(clue: FilenameClue) -> EngineHit:
    resolved_src = clue.original_source_url or clue.source_url
    return EngineHit(
        engine="FilenameParser",
        title=clue.title,
        artist=clue.artist,
        work=clue.work,
        character=clue.character,
        similarity=100.0 if clue.high_confidence else None,
        source_url=resolved_src,
        post_url=clue.post_url,
        extra={
            "note": clue.note,
            "pid": clue.pid,
            "author_id": clue.author_id,
            "platform": clue.platform,
            "tags": clue.tags,
            "original_source_url": clue.original_source_url,
            "original_platform": clue.original_platform,
            "danbooru_post_url": clue.post_url if clue.original_source_url and clue.post_url != clue.original_source_url else "",
        },
    )


def score_image(
    hits: list[EngineHit],
    ai_local_note: str = "",
    filename_clue: FilenameClue | None = None,
) -> ScoredImageResult:
    """Classify an image into MATCHED / AMBIGUOUS / AI_LOCAL / UNMATCHED."""
    all_hits = [h for h in hits if not h.extra.get("visual_rejected")]
    if filename_clue and filename_clue.matched and filename_clue.high_confidence:
        if not any(h.engine == "FilenameParser" for h in all_hits):
            all_hits.insert(0, filename_clue_to_hit(filename_clue))

    if not all_hits:
        if ai_local_note:
            return ScoredImageResult(
                tier="AI_LOCAL",
                reason=ai_local_note,
                best_engine="Metadata",
                best_work="AI生成图",
            )
        rejected_count = sum(1 for h in hits if h.extra.get("visual_rejected"))
        reason = (
            f"已有 {rejected_count} 条低置信度候选但缩略图视觉复核不符，已自动过滤"
            if rejected_count > 0
            else "各引擎均未返回候选结果"
        )
        return ScoredImageResult(tier="UNMATCHED", reason=reason)

    sorted_hits = sorted(all_hits, key=_hit_priority_score, reverse=True)
    top = sorted_hits[0]
    top_key = _canonical_artwork_key(top.source_url or top.post_url)

    def _is_trusted_hit(h: EngineHit) -> bool:
        if h is top:
            return True
        if (h.extra or {}).get("thumb_verified") is True:
            return True
        ck = _canonical_artwork_key(h.source_url or h.post_url)
        if top_key and ck == top_key:
            return True
        sim = h.similarity or 0.0
        if h.engine == "FilenameParser" and sim >= 95.0:
            return True
        if h.engine == "SauceNAO" and sim >= 80.0:
            return True
        if h.engine == "Trace.moe" and sim >= 90.0:
            return True
        if h.engine == "Iqdb" and sim >= 85.0:
            return True
        if h.engine == "Soutubot" and sim >= 88.0:
            return True
        if h.engine == "Ascii2d" and (
            "pixiv.net/artworks/" in h.source_url
            or "pixiv.net/i/" in h.source_url
            or "pixiv.net/member_illust" in h.source_url
            or "x.com/" in h.source_url
            or "twitter.com/" in h.source_url
        ):
            return True
        return False

    trusted_for_meta = [h for h in sorted_hits if _is_trusted_hit(h)]

    # Pick richest artist/work/character/url from trusted hits only (never leak unrelated low-sim SauceNAO artist)
    best_artist = next((h.artist for h in trusted_for_meta if h.artist.strip()), "")
    best_work = next((h.work for h in trusted_for_meta if h.work.strip()), "")
    best_char = next((h.character for h in trusted_for_meta if h.character.strip()), "")
    if not best_work or not best_char:
        for h in sorted_hits:
            if h.engine == "AnimeTrace":
                if not best_work and h.work.strip():
                    best_work = h.work.strip()
                if not best_char and h.character.strip():
                    best_char = h.character.strip()
    best_title = next((h.title for h in trusted_for_meta if h.title.strip()), "")
    best_original_source_url = next(
        (str((h.extra or {}).get("original_source_url") or "").strip() for h in trusted_for_meta if (h.extra or {}).get("original_source_url")),
        (filename_clue.original_source_url if filename_clue else ""),
    )
    best_booru_url = next(
        (str((h.extra or {}).get("danbooru_post_url") or "").strip() for h in trusted_for_meta if (h.extra or {}).get("danbooru_post_url")),
        (
            filename_clue.post_url
            if filename_clue and filename_clue.original_source_url and filename_clue.post_url != filename_clue.original_source_url
            else ""
        ),
    )
    best_url = best_original_source_url or next(
        (h.source_url or h.post_url for h in trusted_for_meta if (h.source_url or h.post_url).strip()),
        "",
    )
    best_pid = ""
    best_author_id = ""
    for h in trusted_for_meta:
        hp, ha = extract_ids_from_hit(h)
        if not best_pid and hp:
            best_pid = hp
        if not best_author_id and ha:
            best_author_id = ha
    if not best_pid and filename_clue and filename_clue.pid:
        best_pid = filename_clue.pid
    if not best_author_id and filename_clue and filename_clue.author_id:
        best_author_id = filename_clue.author_id
    best_sim = (
        top.similarity
        if top.similarity is not None
        else max((h.similarity for h in trusted_for_meta if h.similarity is not None), default=None)
    )

    # Check multi-engine consensus on canonical artwork key
    key_engines: dict[str, set[str]] = {}
    for h in sorted_hits:
        ck = _canonical_artwork_key(h.source_url or h.post_url)
        if ck:
            key_engines.setdefault(ck, set()).add(h.engine)
    has_consensus = any(len(engs) >= 2 for engs in key_engines.values())

    tags: list[str] = []
    if filename_clue and filename_clue.tags:
        tags.extend(filename_clue.tags)

    if filename_clue and filename_clue.matched and filename_clue.high_confidence:
        return ScoredImageResult(
            tier="MATCHED",
            reason=f"⚡ 文件名识别 ({filename_clue.note})",
            best_engine="FilenameParser",
            best_similarity=100.0,
            best_artist=best_artist or filename_clue.artist,
            best_work=best_work or filename_clue.work,
            best_character=best_char or filename_clue.character,
            best_title=best_title or filename_clue.title,
            best_source_url=best_url or filename_clue.original_source_url or filename_clue.source_url,
            best_pid=best_pid or filename_clue.pid,
            best_author_id=best_author_id or filename_clue.author_id,
            best_original_source_url=best_original_source_url or filename_clue.original_source_url,
            best_booru_url=best_booru_url,
            tags=tags,
        )

    is_matched = False
    reason = ""
    matched_hit: EngineHit | None = None
    for h in sorted_hits:
        sim = h.similarity or 0.0
        if h.engine == "SauceNAO" and sim >= 80.0:
            is_matched, reason, matched_hit = True, f"SauceNAO 高相似度命中 ({sim}%)", h
            break
        if h.engine == "Trace.moe" and sim >= 90.0:
            is_matched, reason, matched_hit = True, f"Trace.moe 番剧命中 ({sim}%)", h
            break
        if h.engine == "Iqdb" and sim >= 85.0:
            is_matched, reason, matched_hit = True, f"Iqdb 高相似度命中 ({sim}%)", h
            break
        if h.engine == "Soutubot" and sim >= 88.0:
            is_matched, reason, matched_hit = True, f"Soutubot 高相似度命中 ({sim}%)", h
            break
        if h.engine == "Ascii2d" and (
            "pixiv.net/artworks/" in h.source_url
            or "pixiv.net/i/" in h.source_url
            or "pixiv.net/member_illust" in h.source_url
            or "x.com/" in h.source_url
            or "twitter.com/" in h.source_url
        ):
            is_matched, reason, matched_hit = True, f"Ascii2d 命中原帖 ({h.source_url})", h
            break
        if h.extra.get("thumb_verified") is True and (
            (h.similarity is not None and h.similarity >= 65.0)
            or h.engine in ("Ascii2d", "GoogleLens", "Yandex", "EHentai", "Copyseeker", "Baidu")
        ):
            dist = h.extra.get("thumb_dhash_dist")
            is_matched = True
            matched_hit = h
            reason = f"{h.engine} 命中 + 缩略图视觉复核通过 (dHash dist={dist})"
            break

    if not is_matched and has_consensus:
        is_matched = True
        reason = "多引擎交叉印证指向同一出处"

    if is_matched:
        chosen = matched_hit or top
        chosen_pid, chosen_author_id = extract_ids_from_hit(chosen)
        chosen_extra = chosen.extra or {}
        chosen_orig = str(chosen_extra.get("original_source_url") or "").strip() or best_original_source_url
        chosen_booru = str(chosen_extra.get("danbooru_post_url") or "").strip() or best_booru_url
        chosen_url = chosen_orig or (chosen.source_url or chosen.post_url).strip() or best_url
        return ScoredImageResult(
            tier="MATCHED",
            reason=reason,
            best_engine=chosen.engine,
            best_similarity=chosen.similarity if chosen.similarity is not None else best_sim,
            best_artist=chosen.artist.strip() or best_artist,
            best_work=chosen.work.strip() or best_work,
            best_character=chosen.character.strip() or best_char,
            best_title=chosen.title.strip() or best_title,
            best_source_url=chosen_url,
            best_pid=chosen_pid or best_pid,
            best_author_id=chosen_author_id or best_author_id,
            best_original_source_url=chosen_orig,
            best_booru_url=chosen_booru,
            tags=tags,
        )

    if ai_local_note:
        return ScoredImageResult(
            tier="AI_LOCAL",
            reason=ai_local_note,
            best_engine="Metadata",
            best_similarity=best_sim,
            best_artist=best_artist,
            best_work="AI生成图",
            best_character=best_char,
            best_title=best_title,
            best_source_url=best_url,
            best_pid=best_pid,
            best_author_id=best_author_id,
            best_original_source_url=best_original_source_url,
            best_booru_url=best_booru_url,
            tags=tags,
        )

    if sorted_hits:
        return ScoredImageResult(
            tier="AMBIGUOUS",
            reason=f"已有候选线索 ({top.engine})，置信度中等建议核对",
            best_engine=top.engine,
            best_similarity=best_sim,
            best_artist=best_artist,
            best_work=best_work,
            best_character=best_char,
            best_title=best_title,
            best_source_url=best_url,
            best_pid=best_pid,
            best_author_id=best_author_id,
            best_original_source_url=best_original_source_url,
            best_booru_url=best_booru_url,
            tags=tags,
        )

    return ScoredImageResult(tier="UNMATCHED", reason="未找到可靠来源")
