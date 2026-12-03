"""Deterministic confidence scoring and tier classification for search hits."""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from .engines.fast_engines import EngineHit
from .filename_parser import FilenameClue

_PIXIV_URL_RE = re.compile(r"pixiv\.net/(?:artworks/|member_illust\.php\?.*illust_id=)(\d+)", re.IGNORECASE)
_TWITTER_URL_RE = re.compile(r"(?:twitter|x)\.com/([^/]+)/status/(\d+)", re.IGNORECASE)
_DANBOORU_URL_RE = re.compile(r"danbooru\.donmai\.us/posts/(\d+)", re.IGNORECASE)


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
        return 1000.0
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


def filename_clue_to_hit(clue: FilenameClue) -> EngineHit:
    return EngineHit(
        engine="FilenameParser",
        title=clue.title,
        artist=clue.artist,
        work=clue.work,
        character=clue.character,
        similarity=100.0 if clue.high_confidence else None,
        source_url=clue.source_url,
        post_url=clue.post_url,
        extra={"note": clue.note, "pid": clue.pid, "platform": clue.platform, "tags": clue.tags},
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

    # Pick richest artist/work/character/url across top hits
    best_artist = next((h.artist for h in sorted_hits if h.artist.strip()), "")
    best_work = next((h.work for h in sorted_hits if h.work.strip()), "")
    best_char = next((h.character for h in sorted_hits if h.character.strip()), "")
    best_title = next((h.title for h in sorted_hits if h.title.strip()), "")
    best_url = next((h.source_url or h.post_url for h in sorted_hits if (h.source_url or h.post_url).strip()), "")
    best_sim = max((h.similarity for h in sorted_hits if h.similarity is not None), default=None)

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
            best_source_url=best_url or filename_clue.source_url,
            tags=tags,
        )

    is_matched = False
    reason = ""
    for h in sorted_hits:
        sim = h.similarity or 0.0
        if h.engine == "SauceNAO" and sim >= 80.0:
            is_matched, reason = True, f"SauceNAO 高相似度命中 ({sim}%)"
            break
        if h.engine == "Trace.moe" and sim >= 90.0:
            is_matched, reason = True, f"Trace.moe 番剧命中 ({sim}%)"
            break
        if h.engine in ("Iqdb", "Soutubot") and sim >= 85.0:
            is_matched, reason = True, f"{h.engine} 高相似度命中 ({sim}%)"
            break
        if h.engine == "Ascii2d" and (
            "pixiv.net/artworks/" in h.source_url or "x.com/" in h.source_url or "twitter.com/" in h.source_url
        ):
            is_matched, reason = True, f"Ascii2d 命中原帖 ({h.source_url})"
            break
        if h.extra.get("thumb_verified") is True and (
            (h.similarity is not None and h.similarity >= 65.0)
            or h.engine in ("Ascii2d", "GoogleLens", "Yandex", "EHentai", "Copyseeker", "Baidu")
        ):
            dist = h.extra.get("thumb_dhash_dist")
            is_matched = True
            reason = f"{h.engine} 命中 + 缩略图视觉复核通过 (dHash dist={dist})"
            break

    if not is_matched and has_consensus:
        is_matched = True
        reason = "多引擎交叉印证指向同一出处"

    if is_matched:
        return ScoredImageResult(
            tier="MATCHED",
            reason=reason,
            best_engine=top.engine,
            best_similarity=best_sim,
            best_artist=best_artist,
            best_work=best_work,
            best_character=best_char,
            best_title=best_title,
            best_source_url=best_url,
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
            tags=tags,
        )

    return ScoredImageResult(tier="UNMATCHED", reason="未找到可靠来源")
