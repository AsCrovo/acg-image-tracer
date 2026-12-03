"""CLI entrypoint for batch searching, safe deterministic organizing, and Orca agent handoff."""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

from core.batch_engine import BatchSearchRunner
from core.bundle import generate_handoff_bundle
from core.config import PcTracerConfig
from core.orca_bridge import OrcaBridge
from core.organizer import apply_organize_plan
from core.scanner import scan_folders
from core.store import PcTracerStore
from presets.agent_presets import BUILTIN_PRESETS, render_prompt_template


def _load_manifest_items(manifest_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw
    if isinstance(raw, dict):
        items = raw.get("items")
        if isinstance(items, list):
            return items
    raise ValueError(f"Invalid manifest JSON format: {manifest_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PC Batch ACG Image Tracer CLI & Agent Callback Tool")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_scan = sub.add_parser("scan", help="Scan folder for duplicates, AI metadata, and filename clues")
    p_scan.add_argument("paths", nargs="+", help="Folder or image paths")

    p_batch = sub.add_parser("batch", help="Run two-tier batch search and generate handoff bundle")
    p_batch.add_argument("paths", nargs="+", help="Folder or image paths")
    p_batch.add_argument("--output", help="Output directory (defaults to <first_input>/_acg_tracer_output)")
    p_batch.add_argument("--no-browser", action="store_true", help="Disable Playwright Tier-2 fallback")

    p_apply = sub.add_parser("apply-plan", help="Deterministically copy/move/report images from manifest JSON")
    p_apply.add_argument("--manifest", required=True, help="Path to batch_manifest.json or revised final_plan.json")
    p_apply.add_argument("--output", required=True, help="Target output root directory")
    p_apply.add_argument("--mode", choices=["copy", "move", "report_only"], default="copy")
    p_apply.add_argument(
        "--write-metadata",
        action="store_true",
        help="Write lossless XMP/EXIF/PNG provenance tags into copied/moved images",
    )

    p_orca = sub.add_parser("orca-dispatch", help="Launch or handoff a batch bundle to a custom Orca agent")
    p_orca.add_argument("--manifest", required=True, help="Path to batch_manifest.json")
    p_orca.add_argument("--agent", default="", help="Orca agent id (e.g. dsh, antigravity)")
    p_orca.add_argument("--model", default="", help="Optional model id")
    p_orca.add_argument("--effort", default="", help="Optional effort level")
    p_orca.add_argument("--surface", choices=["auto", "chat", "terminal"], default="auto")
    p_orca.add_argument("--worktree", default="", help="Optional Orca worktree selector")
    p_orca.add_argument("--session", default="", help="Existing orca_session_id to handoff to instead of launching new")
    p_orca.add_argument("--preset", choices=list(BUILTIN_PRESETS.keys()), default="full_organize")

    args = parser.parse_args(argv)
    cfg = PcTracerConfig.load()

    if args.cmd == "scan":
        summary = scan_folders([Path(p) for p in args.paths])
        payload = {
            "total": len(summary.items),
            "unique": summary.unique_count,
            "duplicates": summary.duplicate_count,
            "ai_local": summary.ai_local_count,
            "filename_matched": sum(1 for x in summary.items if x.filename_clue.matched),
            "items": [
                {
                    "file_name": x.file_name,
                    "file_path": x.file_path,
                    "resolution": f"{x.width}x{x.height}",
                    "duplicate_of": x.duplicate_of,
                    "ai_local_note": x.ai_local_note,
                    "filename_clue": x.filename_clue.to_dict(),
                }
                for x in summary.items
            ],
        }
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    if args.cmd == "batch":
        in_paths = [Path(p).resolve() for p in args.paths]
        base_dir = in_paths[0] if in_paths[0].is_dir() else in_paths[0].parent
        out_dir = Path(args.output).resolve() if args.output else base_dir / "_acg_tracer_output"
        if args.no_browser:
            cfg.enable_browser_fallback = False
        store = PcTracerStore(cfg.db_path)
        runner = BatchSearchRunner(cfg, store)
        try:
            run_id, items = asyncio.run(runner.run(in_paths, out_dir))
            bundle = generate_handoff_bundle(run_id, items, out_dir)
            print(
                json.dumps(
                    {
                        "run_id": run_id,
                        "total": len(items),
                        "manifest_path": str(bundle.manifest_path),
                        "unmatched_path": str(bundle.unmatched_path),
                        "gallery_html_path": str(bundle.gallery_html_path),
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
        finally:
            store.close()
        return 0

    if args.cmd == "apply-plan":
        manifest_path = Path(args.manifest).resolve()
        out_dir = Path(args.output).resolve()
        items = _load_manifest_items(manifest_path)
        res = apply_organize_plan(items, out_dir, mode=args.mode, write_metadata=args.write_metadata)
        print(
            json.dumps(
                {
                    "mode": res.mode,
                    "output_dir": res.output_dir,
                    "processed_count": res.processed_count,
                    "metadata_written_count": res.metadata_written_count,
                    "undo_script_path": res.undo_script_path,
                    "report_path": res.report_path,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0

    if args.cmd == "orca-dispatch":
        manifest_path = Path(args.manifest).resolve()
        out_dir = manifest_path.parent
        unmatched_path = out_dir / "unmatched_queue.json"
        pc_cli_path = str(Path(__file__).resolve())
        server_cli_path = str((Path(__file__).resolve().parent.parent / "server" / "tracer_cli.py").resolve())

        _, tmpl = BUILTIN_PRESETS[args.preset]
        prompt = render_prompt_template(
            tmpl,
            manifest_path=str(manifest_path),
            unmatched_path=str(unmatched_path),
            output_dir=str(out_dir),
            pc_cli_path=pc_cli_path,
            server_cli_path=server_cli_path,
            organize_mode=cfg.organize_mode,
        )
        bridge = OrcaBridge(cfg.resolved_orca_command())
        agent_id = args.agent.strip()
        if not agent_id and not args.session:
            installed = bridge.list_installed_agents()
            default_ag = next((a for a in installed if a.is_default), None) or (installed[0] if installed else None)
            agent_id = default_ag.id if default_ag else "dsh"

        if args.session:
            res = bridge.handoff_to_session(
                session_id=args.session,
                subject="二次元批量图片溯源与整理任务",
                prompt=prompt,
                body_file=out_dir / "agent_prompt.md",
            )
        else:
            res = bridge.launch_agent(
                agent_id=agent_id,
                prompt=prompt,
                worktree_selector=args.worktree,
                model=args.model,
                effort=args.effort,
                surface=args.surface,
                focus=True,
                prompt_file=out_dir / "agent_prompt.md",
            )
        print(
            json.dumps(
                {
                    "ok": res.ok,
                    "mode": res.mode,
                    "session_handle": res.session_handle,
                    "outcome_kind": res.outcome_kind,
                    "detail": res.detail,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0 if res.ok else 1

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
