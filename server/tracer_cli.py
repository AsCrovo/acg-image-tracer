"""Standalone CLI / Local Agent wrapper for tracer_core (reusable for future PC batch workflow)."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path

from tracer_core.ai_pipeline import AiProvenanceService
from tracer_core.cache import TraceCache
from tracer_core.config import load_config

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}


async def _process_one(service: AiProvenanceService, path: Path, deep: bool, force: bool) -> dict:
    data = path.read_bytes()
    stage1 = await service.run_fast_triage(data, force_refresh=force)
    out = {"file": str(path), "stage1": stage1}
    if deep:
        stage2 = await service.run_deep_search(
            data, stage1_summary=json.dumps(stage1.get("characters", []), ensure_ascii=False), force_refresh=force
        )
        out["stage2"] = stage2
    return out


async def _main() -> None:
    parser = argparse.ArgumentParser(description="ACG Image Tracer CLI (shared core with server)")
    parser.add_argument("target", help="Image file or folder path")
    parser.add_argument("--deep", action="store_true", help="Also run Stage 2 Pro grounded search")
    parser.add_argument("--force", action="store_true", help="Bypass perceptual hash cache")
    parser.add_argument("--json-out", help="Optional output JSON report path")
    args = parser.parse_args()

    target = Path(args.target)
    files = (
        [target]
        if target.is_file()
        else sorted(p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in IMAGE_EXTS)
    )

    cfg = load_config()
    cache = TraceCache(cfg.db_path)
    service = AiProvenanceService(cfg, cache)
    try:
        results = []
        for f in files:
            results.append(await _process_one(service, f, deep=args.deep, force=args.force))
        rendered = json.dumps(results, ensure_ascii=False, indent=2)
        if args.json_out:
            Path(args.json_out).write_text(rendered, encoding="utf-8")
        else:
            print(rendered)
    finally:
        cache.close()


if __name__ == "__main__":
    asyncio.run(_main())
