"""Deterministic file organizer with copy/move/report_only modes and PowerShell rollback."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .metadata_writer import metadata_from_item, write_image_metadata

_WIN_ILLEGAL_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def ps_quote(value: str | Path) -> str:
    """Safely wrap a literal path/string in PowerShell single quotes."""
    return "'" + str(value).replace("'", "''") + "'"


def sanitize_path_segment(name: str, fallback: str = "未分类", max_len: int = 64) -> str:
    cleaned = _WIN_ILLEGAL_RE.sub("_", (name or "").strip()).strip(". ")
    if not cleaned:
        return fallback
    return cleaned[:max_len].strip(". ") or fallback


def _unique_dest_path(dest_dir: Path, filename: str) -> Path:
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem = Path(filename).stem
    suffix = Path(filename).suffix
    idx = 1
    while True:
        alt = dest_dir / f"{stem}_{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


@dataclass(slots=True)
class OrganizeResult:
    mode: str
    output_dir: str
    processed_count: int = 0
    metadata_written_count: int = 0
    copied_or_moved: list[dict[str, str]] = field(default_factory=list)
    undo_script_path: str = ""
    report_path: str = ""


def apply_organize_plan(
    items: list[dict[str, Any]],
    output_dir: Path,
    mode: str = "copy",
    write_metadata: bool = False,
) -> OrganizeResult:
    """
    Safely organize images according to manifest/plan items.

    - `copy` (default): copies images into structured folders under `output_dir` (source untouched).
    - `move`: moves images into structured folders and emits `undo_organize.ps1` to restore originals.
    - `report_only`: writes the structured Markdown summary without copying/moving image files.
    """
    if mode not in ("copy", "move", "report_only"):
        raise ValueError(f"Unsupported organize mode: {mode}")

    output_dir.mkdir(parents=True, exist_ok=True)
    undo_lines = [
        "# PowerShell 一键还原脚本",
        "$ErrorActionPreference = 'Stop'",
    ]
    operations: list[dict[str, str]] = []
    metadata_written_count = 0
    report_lines = [
        "# 图片归类整理结果报告",
        "",
        f"- 执行模式：`{mode}`",
        f"- 目标目录：`{output_dir}`",
        "",
        "| 原文件 | 归类分类 | 画师 | 作品 | 出处链接 | 目标路径 |",
        "| :--- | :--- | :--- | :--- | :--- | :--- |",
    ]

    for item in items:
        src = Path(item["file_path"])
        tier = str(item.get("tier") or "UNMATCHED")
        artist = str(item.get("best_artist") or item.get("artist") or "").strip()
        work = str(item.get("best_work") or item.get("work") or "").strip()
        source_url = str(item.get("best_source_url") or item.get("source_url") or "").strip()
        target_subdir_override = str(item.get("target_folder") or "").strip()

        if target_subdir_override:
            rel_parts = [sanitize_path_segment(p) for p in target_subdir_override.replace("\\", "/").split("/") if p]
            target_dir = output_dir.joinpath(*rel_parts)
        elif tier == "MATCHED":
            group = sanitize_path_segment(work or artist, fallback="已确定来源")
            target_dir = output_dir / "01_已确定来源" / group
        elif tier == "AMBIGUOUS":
            target_dir = output_dir / "02_疑似待确认"
        elif tier == "AI_LOCAL":
            target_dir = output_dir / "03_本地AI生成图"
        else:
            target_dir = output_dir / "04_未找到_待深挖"

        dest_display = "(仅报告，未移动/复制)"
        if mode != "report_only" and src.is_file():
            target_dir.mkdir(parents=True, exist_ok=True)
            dest_name = sanitize_path_segment(src.stem, fallback="image", max_len=96) + src.suffix
            dest_path = _unique_dest_path(target_dir, dest_name)
            if mode == "copy":
                shutil.copy2(src, dest_path)
                undo_lines.append(
                    f"if (Test-Path -LiteralPath {ps_quote(dest_path)}) {{ Remove-Item -Force -LiteralPath {ps_quote(dest_path)} }}"
                )
            elif mode == "move":
                shutil.move(str(src), str(dest_path))
                undo_lines.append(
                    f"if (Test-Path -LiteralPath {ps_quote(dest_path)}) {{ New-Item -ItemType Directory -Force -Path {ps_quote(src.parent)} | Out-Null; Move-Item -Force -LiteralPath {ps_quote(dest_path)} -Destination {ps_quote(src)} }}"
                )
            if write_metadata:
                meta = metadata_from_item(item)
                if write_image_metadata(dest_path, meta):
                    metadata_written_count += 1
            dest_display = str(dest_path)
            operations.append({"src": str(src), "dest": str(dest_path), "tier": tier})

        link = f"[链接]({source_url})" if source_url else "-"
        report_lines.append(
            f"| {src.name} | {tier} | {artist or '-'} | {work or '-'} | {link} | {dest_display} |"
        )

    undo_path = output_dir / "undo_organize.ps1"
    if mode != "report_only":
        undo_path.write_text("\n".join(undo_lines) + "\n", encoding="utf-8-sig")

    report_path = output_dir / "归类整理结果.md"
    report_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")

    return OrganizeResult(
        mode=mode,
        output_dir=str(output_dir),
        processed_count=len(operations) if mode != "report_only" else len(items),
        metadata_written_count=metadata_written_count,
        copied_or_moved=operations,
        undo_script_path=str(undo_path) if mode != "report_only" else "",
        report_path=str(report_path),
    )
