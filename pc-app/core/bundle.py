"""Generates structured handoff manifests and offline HTML/Markdown/CSV reports."""

from __future__ import annotations

import csv
import html
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PIL import Image, ImageOps

from .store import StoredBatchItem


@dataclass(slots=True)
class BundlePaths:
    output_dir: Path
    manifest_path: Path
    unmatched_path: Path
    gallery_html_path: Path
    markdown_report_path: Path
    csv_path: Path


def _build_thumbnail(src_path: Path, thumb_path: Path) -> str:
    try:
        thumb_path.parent.mkdir(parents=True, exist_ok=True)
        if not thumb_path.exists():
            with Image.open(src_path) as img:
                norm = ImageOps.exif_transpose(img).convert("RGB")
                norm.thumbnail((320, 320), Image.Resampling.LANCZOS)
                norm.save(thumb_path, format="JPEG", quality=80)
        return f"_thumbnails/{thumb_path.name}"
    except Exception:
        return ""


def generate_handoff_bundle(
    run_id: str,
    items: list[StoredBatchItem],
    output_dir: Path,
) -> BundlePaths:
    """Create manifest JSONs, offline gallery HTML, CSV, and Markdown report for review/Agent handoff."""
    output_dir.mkdir(parents=True, exist_ok=True)
    thumbs_dir = output_dir / "_thumbnails"

    manifest_records: list[dict[str, Any]] = []
    unmatched_records: list[dict[str, Any]] = []

    for it in items:
        scored = it.scored or {}
        tier = scored.get("tier") or "UNMATCHED"
        rel_thumb = _build_thumbnail(Path(it.file_path), thumbs_dir / f"{it.sha256[:16]}.jpg")

        rec = {
            "file_path": it.file_path,
            "file_name": it.file_name,
            "sha256": it.sha256,
            "width": it.width,
            "height": it.height,
            "duplicate_of": it.duplicate_of,
            "ai_local_note": it.ai_local_note,
            "filename_clue": it.filename_clue,
            "tier": tier,
            "reason": scored.get("reason", ""),
            "best_engine": scored.get("best_engine", ""),
            "best_similarity": scored.get("best_similarity"),
            "best_artist": scored.get("best_artist", ""),
            "best_work": scored.get("best_work", ""),
            "best_character": scored.get("best_character", ""),
            "best_title": scored.get("best_title", ""),
            "best_source_url": scored.get("best_source_url", ""),
            "thumbnail_rel": rel_thumb,
            "engine_hits": it.engine_hits,
        }
        manifest_records.append(rec)
        if tier in ("UNMATCHED", "AMBIGUOUS"):
            unmatched_records.append(rec)

    manifest_path = output_dir / "batch_manifest.json"
    manifest_path.write_text(
        json.dumps({"run_id": run_id, "total": len(manifest_records), "items": manifest_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    unmatched_path = output_dir / "unmatched_queue.json"
    unmatched_path.write_text(
        json.dumps({"run_id": run_id, "total": len(unmatched_records), "items": unmatched_records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    csv_path = output_dir / "results.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["文件名", "分级", "最佳引擎", "相似度", "画师", "作品", "角色", "来源链接", "判定说明", "文件路径"])
        for r in manifest_records:
            writer.writerow(
                [
                    r["file_name"],
                    r["tier"],
                    r["best_engine"],
                    r["best_similarity"] if r["best_similarity"] is not None else "",
                    r["best_artist"],
                    r["best_work"],
                    r["best_character"],
                    r["best_source_url"],
                    r["reason"],
                    r["file_path"],
                ]
            )

    md_path = output_dir / "溯源汇总报告.md"
    counts = {"MATCHED": 0, "AMBIGUOUS": 0, "AI_LOCAL": 0, "UNMATCHED": 0}
    for r in manifest_records:
        counts[r["tier"]] = counts.get(r["tier"], 0) + 1

    md_lines = [
        "# 二次元图片批量溯源汇总报告",
        "",
        f"- 任务 ID：`{run_id}`",
        f"- 总图片数：**{len(manifest_records)}**",
        f"- 🟢 已确定来源：**{counts['MATCHED']}** | 🟡 疑似待裁决：**{counts['AMBIGUOUS']}** | 🤖 本地AI图：**{counts['AI_LOCAL']}** | 🔴 未找到：**{counts['UNMATCHED']}**",
        "",
        "| 文件名 | 分级 | 画师 | 作品/角色 | 来源链接 | 说明 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in manifest_records:
        wc = " / ".join(x for x in (r["best_work"], r["best_character"]) if x)
        link = f"[查看出处]({r['best_source_url']})" if r["best_source_url"] else "-"
        md_lines.append(
            f"| {r['file_name']} | {r['tier']} | {r['best_artist'] or '-'} | {wc or '-'} | {link} | {r['reason'] or '-'} |"
        )
    md_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    gallery_path = output_dir / "review_gallery.html"
    gallery_path.write_text(_render_gallery_html(manifest_records, counts), encoding="utf-8")

    return BundlePaths(
        output_dir=output_dir,
        manifest_path=manifest_path,
        unmatched_path=unmatched_path,
        gallery_html_path=gallery_path,
        markdown_report_path=md_path,
        csv_path=csv_path,
    )


def _render_gallery_html(records: list[dict[str, Any]], counts: dict[str, int]) -> str:
    cards: list[str] = []
    for r in records:
        tier = r["tier"]
        badge_cls = {
            "MATCHED": "matched",
            "AMBIGUOUS": "ambiguous",
            "AI_LOCAL": "ai",
            "UNMATCHED": "unmatched",
        }.get(tier, "unmatched")
        thumb = html.escape(r["thumbnail_rel"] or "")
        fname = html.escape(r["file_name"])
        artist = html.escape(r["best_artist"] or "未知画师")
        work_char = html.escape(" · ".join(x for x in (r["best_work"], r["best_character"]) if x) or "未识别作品")
        reason = html.escape(r["reason"] or "")
        url = html.escape(r["best_source_url"] or "")
        link_html = f'<a href="{url}" target="_blank">打开出处链接 ↗</a>' if url else '<span class="muted">暂无直链</span>'
        img_tag = f'<img src="{thumb}" loading="lazy" alt="{fname}"/>' if thumb else '<div class="no-img">无预览</div>'
        cards.append(
            f"""
            <div class="card" data-tier="{html.escape(tier)}">
              <div class="thumb">{img_tag}<span class="badge {badge_cls}">{html.escape(tier)}</span></div>
              <div class="meta">
                <div class="title" title="{fname}">{fname}</div>
                <div class="sub">画师：{artist}</div>
                <div class="sub">{work_char}</div>
                <div class="reason">{reason}</div>
                <div class="actions">{link_html}</div>
              </div>
            </div>
            """
        )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8"/>
<title>二次元批量图片溯源离线画廊</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif; margin: 0; background: #12141c; color: #eceef6; }}
  header {{ position: sticky; top: 0; background: #1a1d29; padding: 14px 20px; border-bottom: 1px solid #2b3042; z-index: 10; display: flex; gap: 10px; flex-wrap: wrap; align-items: center; }}
  button {{ border: 1px solid #3c425c; background: #242838; color: #eceef6; padding: 6px 12px; border-radius: 999px; cursor: pointer; }}
  button.active {{ background: #4f63d2; border-color: #4f63d2; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 14px; padding: 18px; }}
  .card {{ background: #1a1d29; border: 1px solid #2b3042; border-radius: 12px; overflow: hidden; display: flex; flex-direction: column; }}
  .thumb {{ position: relative; height: 210px; background: #0d0f15; display: flex; align-items: center; justify-content: center; }}
  .thumb img {{ max-width: 100%; max-height: 100%; object-fit: contain; }}
  .badge {{ position: absolute; top: 8px; right: 8px; padding: 3px 8px; border-radius: 6px; font-size: 12px; font-weight: 600; }}
  .matched {{ background: #1b5e20; }} .ambiguous {{ background: #e65100; }} .ai {{ background: #4a148c; }} .unmatched {{ background: #b71c1c; }}
  .meta {{ padding: 12px; display: flex; flex-direction: column; gap: 4px; font-size: 13px; }}
  .title {{ font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .sub, .reason {{ color: #a7adc6; font-size: 12px; }}
  .actions a {{ color: #8fa4ff; text-decoration: none; font-weight: 600; }}
  .muted {{ color: #6e748c; }}
</style>
</head>
<body>
<header>
  <strong>批量溯源画廊</strong>
  <button class="active" onclick="filterTier('ALL', this)">全部 ({len(records)})</button>
  <button onclick="filterTier('MATCHED', this)">🟢 已确定 ({counts['MATCHED']})</button>
  <button onclick="filterTier('AMBIGUOUS', this)">🟡 疑似 ({counts['AMBIGUOUS']})</button>
  <button onclick="filterTier('AI_LOCAL', this)">🤖 本地AI ({counts['AI_LOCAL']})</button>
  <button onclick="filterTier('UNMATCHED', this)">🔴 未找到 ({counts['UNMATCHED']})</button>
</header>
<div class="grid">{''.join(cards)}</div>
<script>
function filterTier(tier, btn) {{
  document.querySelectorAll('header button').forEach(b => b.classList.remove('active'));
  btn.classList.add('active');
  document.querySelectorAll('.card').forEach(c => {{
    c.style.display = (tier === 'ALL' || c.dataset.tier === tier) ? 'flex' : 'none';
  }});
}}
</script>
</body>
</html>"""
