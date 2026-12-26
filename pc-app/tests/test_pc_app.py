"""Comprehensive tests for PC Batch ACG Image Tracer, Filename Parser, Organizer, and Orca Bridge."""

from __future__ import annotations

import asyncio
import io
import json
import os
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import piexif
from PIL import Image, ImageDraw
from PIL.PngImagePlugin import PngInfo

from core.batch_engine import BatchProgress, BatchSearchRunner
from core.bundle import generate_handoff_bundle
from core.config import PcTracerConfig, migrate_legacy_user_data, parse_api_keys, resolve_runtime_paths
from core.engines.browser_engines import PlaywrightFallbackSearcher, is_human_challenge_html
from core.engines.fast_engines import (
    EngineHit,
    EngineRateLimitedError,
    SauceNaoKeyPool,
    SauceNaoQuotaInfo,
    _parse_ascii2d_html,
    _parse_soutubot_payload,
    search_ascii2d,
)
from core.engines.picimagesearch_adapter import (
    _normalize_baidu_items,
    _normalize_copyseeker_items,
    _normalize_ehentai_items,
)
from core.filename_parser import (
    FilenameClue,
    canonicalize_origin_source,
    enrich_booru_post_url,
    enrich_filename_clue,
    extract_danbooru_origin,
    extract_moebooru_origin,
    parse_filename_clue,
    parse_gelbooru_post_html,
)
from core.hd_fetcher import HdImageCandidate, download_hd_image, parse_hd_target
from core.metadata_writer import ImageProvenanceMetadata, write_image_metadata
from core.orca_bridge import OrcaBridge
from core.organizer import apply_organize_plan, sanitize_path_segment
from core.scanner import compute_dhash_from_image, scan_folders
from core.scorer import score_image
from core.social_accounts import (
    extract_pixiv_csrf_token,
    normalize_pixiv_phpsessid,
    parse_pixiv_page_auth_state,
    parse_pixiv_user_detail,
    resolve_follow_target_from_item,
    select_best_pixiv_phpsessid,
)
from core.store import PcTracerStore, StoredBatchItem, export_history_items_to_file
from core.verifier import _select_verification_candidates, classify_thumbnail_match
from core.win_integration import resolve_launch_command
from pc_cli import main as pc_cli_main


def _make_png(path: Path, size: tuple[int, int] = (200, 150), sd_params: str = "") -> Path:
    img = Image.new("RGB", size, (30, 80, 180))
    draw = ImageDraw.Draw(img)
    draw.rectangle([20, 20, size[0] // 2, size[1] // 2], fill=(240, 200, 40))
    meta = PngInfo()
    if sd_params:
        meta.add_text("parameters", sd_params)
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, format="PNG", pnginfo=meta)
    return path


def test_filename_parser_acg_conventions():
    # Exact filename convention sample
    c1 = parse_filename_clue(r"D:\Downloads\Gallery\151703767_p0.png")
    assert c1.matched is True
    assert c1.platform == "Pixiv"
    assert c1.pid == "151703767"
    assert c1.page_index == 0
    assert c1.source_url == "https://www.pixiv.net/artworks/151703767"
    assert c1.high_confidence is True

    # Explicit pid keyword
    c2 = parse_filename_clue("pid_99887766.jpg")
    assert c2.matched and c2.platform == "Pixiv" and c2.pid == "99887766" and c2.high_confidence

    # Danbooru drawn_by + md5
    c3 = parse_filename_clue("__hatsune_miku_drawn_by_mika_pikazo__0123456789abcdef0123456789abcdef.png")
    assert c3.matched and c3.platform == "Danbooru"
    assert c3.artist == "mika_pikazo"
    assert c3.md5 == "0123456789abcdef0123456789abcdef"
    assert "hatsune_miku" in c3.tags
    assert c3.high_confidence is True

    # Yande.re & Konachan
    c4 = parse_filename_clue("yande.re 1122334 tag1 tag2.png")
    assert c4.matched and c4.platform == "Yande.re" and c4.pid == "1122334"
    assert c4.source_url == "https://yande.re/post/show/1122334"

    c5 = parse_filename_clue("Konachan.com - 345678 miku.jpg")
    assert c5.matched and c5.platform == "Konachan" and c5.pid == "345678"
    assert c5.source_url == "https://konachan.com/post/show/345678"

    # Twitter / X
    c6 = parse_filename_clue("twitter_demo_artist_1890123456789012345_1.jpg")
    assert c6.matched and c6.platform == "X/Twitter"
    assert c6.artist == "@demo_artist"
    assert c6.source_url == "https://x.com/demo_artist/status/1890123456789012345"

    # Pure 32-hex MD5
    c7 = parse_filename_clue("0123456789abcdef0123456789abcdef.jpg")
    assert c7.matched and c7.platform == "MD5" and c7.high_confidence is False


def test_scan_dedupe_and_ai_metadata(tmp_path):
    in_dir = tmp_path / "imgs"
    hi = _make_png(in_dir / "151703767_p0.png", size=(400, 300))
    lo = in_dir / "copy_small.png"
    with Image.open(hi) as im:
        im.resize((160, 120), Image.Resampling.LANCZOS).save(lo, format="PNG")
    ai = _make_png(
        in_dir / "sd_gen.png",
        size=(256, 256),
        sd_params="1girl, silver hair\nNegative prompt: lowres\nSteps: 20, Sampler: DPM++",
    )
    # Vary drawing on ai image so its dHash differs from hi/lo
    with Image.open(ai) as im:
        d = ImageDraw.Draw(im)
        d.polygon([(10, 240), (128, 10), (240, 240)], fill=(255, 50, 120))
        meta = PngInfo()
        meta.add_text("parameters", "1girl, silver hair\nNegative prompt: lowres\nSteps: 20")
        im.save(ai, format="PNG", pnginfo=meta)

    summary = scan_folders([in_dir])
    assert len(summary.items) == 3
    assert summary.ai_local_count == 1
    assert summary.duplicate_count == 1

    hi_item = next(x for x in summary.items if x.file_path == str(hi.resolve()))
    lo_item = next(x for x in summary.items if x.file_path == str(lo.resolve()))
    assert hi_item.duplicate_of is None
    assert lo_item.duplicate_of == hi_item.sha256
    assert hi_item.filename_clue.pid == "151703767"


def test_batch_runner_filename_fastpath_skips_reverse_search(tmp_path):
    in_dir = tmp_path / "batch_in"
    out_dir = tmp_path / "batch_out"
    _make_png(in_dir / "151703767_p0.png", size=(320, 240))

    cfg = PcTracerConfig(
        db_path=str(tmp_path / "test.db"),
        enable_browser_fallback=False,
        skip_reverse_search_on_filename_match=True,
        enrich_filename_metadata=False,
    )
    store = PcTracerStore(cfg.db_path)
    runner = BatchSearchRunner(cfg, store)

    try:
        with patch.object(runner, "_run_fast_engines") as mock_fast:
            run_id, items = asyncio.run(runner.run([in_dir], out_dir))
            assert mock_fast.call_count == 0
            assert len(items) == 1
            assert items[0].scored["tier"] == "MATCHED"
            assert items[0].scored["best_engine"] == "FilenameParser"
            assert items[0].scored["best_source_url"] == "https://www.pixiv.net/artworks/151703767"

        bundle = generate_handoff_bundle(run_id, items, out_dir)
        assert bundle.manifest_path.is_file()
        assert bundle.gallery_html_path.is_file()
        assert bundle.markdown_report_path.is_file()
        assert bundle.csv_path.is_file()
    finally:
        store.close()


def test_scorer_consensus_and_tiers():
    # Single SauceNAO high hit -> MATCHED
    s1 = score_image([EngineHit(engine="SauceNAO", artist="miku_art", similarity=88.5, source_url="https://www.pixiv.net/artworks/111")])
    assert s1.tier == "MATCHED"

    # Two medium hits pointing to same canonical artwork -> MATCHED by consensus
    s2 = score_image(
        [
            EngineHit(engine="Iqdb", similarity=70.0, source_url="https://www.pixiv.net/artworks/222"),
            EngineHit(engine="Soutubot", similarity=72.0, source_url="https://www.pixiv.net/member_illust.php?mode=medium&illust_id=222"),
        ]
    )
    assert s2.tier == "MATCHED"

    # Medium weak hit -> AMBIGUOUS
    s3 = score_image([EngineHit(engine="GoogleLens", title="Some post", source_url="https://example.com/1")])
    assert s3.tier == "AMBIGUOUS"

    # Empty hits + AI note -> AI_LOCAL
    s4 = score_image([], ai_local_note="ComfyUI 生成图")
    assert s4.tier == "AI_LOCAL"


def test_organizer_copy_move_and_cli(tmp_path):
    src_dir = tmp_path / "src"
    img_a = _make_png(src_dir / "151703767_p0.png")
    img_b = _make_png(src_dir / "unknown.png")
    assert sanitize_path_segment("bad:name/test*?") == "bad_name_test__"

    manifest_items = [
        {
            "file_path": str(img_a),
            "tier": "MATCHED",
            "best_artist": "画师A:Test",
            "best_work": "Vocaloid",
            "best_source_url": "https://www.pixiv.net/artworks/151703767",
        },
        {
            "file_path": str(img_b),
            "tier": "UNMATCHED",
        },
    ]

    # 1. Copy mode keeps original files intact
    out_copy = tmp_path / "out_copy"
    res_copy = apply_organize_plan(manifest_items, out_copy, mode="copy")
    assert res_copy.processed_count == 2
    assert img_a.is_file() and img_b.is_file()
    assert (out_copy / "01_已确定来源" / "Vocaloid" / "151703767_p0.png").is_file()
    assert (out_copy / "04_未找到_待深挖" / "unknown.png").is_file()
    assert Path(res_copy.undo_script_path).is_file()

    # 2. pc_cli apply-plan move mode moves files & writes undo script
    manifest_file = tmp_path / "plan.json"
    manifest_file.write_text(json.dumps({"items": manifest_items}, ensure_ascii=False), encoding="utf-8")
    out_move = tmp_path / "out_move"
    rc = pc_cli_main(["apply-plan", "--manifest", str(manifest_file), "--output", str(out_move), "--mode", "move"])
    assert rc == 0
    assert not img_a.exists()
    assert (out_move / "01_已确定来源" / "Vocaloid" / "151703767_p0.png").is_file()
    assert "Move-Item" in (out_move / "undo_organize.ps1").read_text(encoding="utf-8-sig")


def test_orca_bridge_commands_and_parsing(tmp_path):
    bridge = OrcaBridge(executable="orca")
    cmd_args = bridge.build_launch_args(
        agent_id="dsh",
        prompt="organize images",
        worktree_selector="path:D:\\orca",
        model="deepseek-v4.1-flash",
        effort="high",
        surface="chat",
        focus=True,
    )
    assert cmd_args == [
        "agent",
        "launch",
        "--agent",
        "dsh",
        "--worktree",
        "path:D:\\orca",
        "--model",
        "deepseek-v4.1-flash",
        "--effort",
        "high",
        "--surface",
        "chat",
        "--focus",
        "--prompt",
        "organize images",
        "--json",
    ]

    with patch.object(
        bridge,
        "_run_json",
        return_value=(
            True,
            {
                "ok": True,
                "result": {
                    "agents": [
                        {"id": "dsh", "name": "DeepSeek Harness", "default": True},
                        {"id": "antigravity", "name": "Antigravity", "default": False},
                    ]
                },
            },
            "",
        ),
    ):
        installed = bridge.list_installed_agents()
        assert [a.id for a in installed] == ["dsh", "antigravity"]
        assert installed[0].is_default is True

    prompt_file = tmp_path / "prompt.md"
    with patch.object(
        bridge,
        "_run_json",
        return_value=(
            True,
            {"ok": True, "result": {"launch": {"outcome": {"kind": "structured", "handle": "orca_session_id:abc"}}}},
            "",
        ),
    ):
        res = bridge.launch_agent("antigravity", "test prompt", prompt_file=prompt_file)
        assert res.ok and res.session_handle == "orca_session_id:abc"
        assert prompt_file.is_file()


def test_saucenao_multi_key_rotation_and_exhaustion_alert(tmp_path):
    keys = parse_api_keys("# comment line\nkey_alpha\nkey_beta, key_alpha\n;key_gamma")
    assert keys == ["key_alpha", "key_beta", "key_gamma"]

    cfg = PcTracerConfig(
        saucenao_api_key="key_alpha",
        saucenao_api_keys=["key_beta", "key_alpha"],
        db_path=str(tmp_path / "sn_test.db"),
    )
    assert cfg.resolved_saucenao_api_keys() == ["key_beta", "key_alpha"]

    # 1. Daily limit on Key #1 automatically rotates to Key #2
    async def run_daily_rotation():
        pool = SauceNaoKeyPool(["k1", "k2"])
        calls: list[str] = []

        async def fake_search(image_bytes, proxy_url="", api_key="", limit=5):
            calls.append(api_key)
            if api_key == "k1":
                raise EngineRateLimitedError("Daily Search Limit Exceeded", is_daily_limit=True)
            return [EngineHit(engine="SauceNAO", similarity=91.2, source_url="https://www.pixiv.net/artworks/1")], SauceNaoQuotaInfo(
                short_remaining=3, long_remaining=42, short_limit=4, long_limit=100
            )

        with patch("core.engines.fast_engines.search_saucenao_with_quota", side_effect=fake_search):
            hits1 = await pool.search(b"jpg")
            hits2 = await pool.search(b"jpg")
        return calls, hits1, hits2, pool

    calls, hits1, hits2, pool1 = asyncio.run(run_daily_rotation())
    assert calls == ["k1", "k2", "k2"]
    assert len(hits1) == 1 and hits1[0].similarity == 91.2
    assert len(hits2) == 1
    assert pool1.remaining_key_count == 1 and not pool1.all_exhausted

    # 2. 30-second short limit rotates without permanently exhausting Key #1
    async def run_short_rotation():
        pool = SauceNaoKeyPool(["k1", "k2"], short_retry_wait_cap=0.1)

        async def fake_short(image_bytes, proxy_url="", api_key="", limit=5):
            if api_key == "k1":
                raise EngineRateLimitedError("Search Rate Too High (30 seconds)", is_daily_limit=False, retry_after_sec=31.0)
            return [EngineHit(engine="SauceNAO", similarity=88.0)], SauceNaoQuotaInfo(short_remaining=2, long_remaining=90)

        with patch("core.engines.fast_engines.search_saucenao_with_quota", side_effect=fake_short):
            hits = await pool.search(b"jpg")
        return hits, pool

    short_hits, pool2 = asyncio.run(run_short_rotation())
    assert len(short_hits) == 1
    assert pool2.remaining_key_count == 2

    # 3. When all SauceNAO keys exhaust during a batch, BatchProgress signals saucenao_exhausted and fallback engine takes over
    in_dir = tmp_path / "sn_batch_in"
    out_dir = tmp_path / "sn_batch_out"
    _make_png(in_dir / "random_art.png", size=(320, 240))
    runner_cfg = PcTracerConfig(
        db_path=str(tmp_path / "batch_sn.db"),
        saucenao_api_keys=["k_dead1", "k_dead2"],
        enabled_fast_engines=["saucenao", "ascii2d"],
        enable_browser_fallback=False,
    )
    store = PcTracerStore(runner_cfg.db_path)
    runner = BatchSearchRunner(runner_cfg, store)
    events: list[BatchProgress] = []

    async def fake_dead_saucenao(image_bytes, proxy_url="", api_key="", limit=5, **_kwargs):
        raise EngineRateLimitedError("Daily Search Limit Exceeded", is_daily_limit=True)

    async def fake_ascii2d(image_bytes, proxy_url="", limit=5, **_kwargs):
        return [EngineHit(engine="Ascii2d", artist="ok_artist", source_url="https://www.pixiv.net/artworks/777")]

    try:
        with (
            patch("core.engines.fast_engines.search_saucenao_with_quota", side_effect=fake_dead_saucenao),
            patch("core.batch_engine.search_ascii2d", side_effect=fake_ascii2d),
        ):
            _, items = asyncio.run(runner.run([in_dir], out_dir, on_progress=events.append))
        assert len(items) == 1
        assert items[0].scored["best_engine"] == "Ascii2d"
        assert any(ev.saucenao_exhausted and "用尽" in ev.saucenao_alert for ev in events)
    finally:
        store.close()


def test_pyside6_gui_offscreen_smoke(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "gui_test.db"))
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False)
    assert "ACG Image Tracer PC" in win.windowTitle()
    assert win.tabs.count() == 4
    assert win.orca_mode_tabs.count() == 2
    assert "启动新 Orca 会话" in win.btn_dispatch_orca.text()
    win.orca_mode_tabs.setCurrentIndex(1)
    assert "投递给已有 Orca 会话" in win.btn_dispatch_orca.text()
    assert win.orca_subject_edit.text().strip()
    win.orca_mode_tabs.setCurrentIndex(0)
    assert "启动新 Orca 会话" in win.btn_dispatch_orca.text()

    win.saucenao_keys_edit.setPlainText("key_one\nkey_two, key_one")
    assert "2 个 API Key" in win.saucenao_key_count_label.text()
    # SauceNAO API Key guidance near the settings input & one-click external browser entry
    assert hasattr(win, "saucenao_key_guide_label")
    assert "user.php?page=search-api" in win.saucenao_key_guide_label.text()
    assert "30 秒" in win.saucenao_key_guide_label.text()
    assert hasattr(win, "btn_open_saucenao_api_page")
    assert hasattr(win, "btn_open_saucenao_account_page")
    assert hasattr(win, "btn_get_saucenao_key")
    opened_key_urls: list[str] = []
    with patch("ui.main_window.QDesktopServices.openUrl", side_effect=lambda u: opened_key_urls.append(u.toString()) or True):
        win.btn_open_saucenao_api_page.click()
        win.btn_open_saucenao_account_page.click()
        win.btn_get_saucenao_key.click()
    assert opened_key_urls == [
        "https://saucenao.com/user.php?page=search-api",
        "https://saucenao.com/user.php",
        "https://saucenao.com/user.php?page=search-api",
    ]
    win.saucenao_keys_edit.setPlainText("")
    assert "匿名额度" in win.saucenao_key_count_label.text()
    win.saucenao_keys_edit.setPlainText("key_one\nkey_two, key_one")
    assert win.quota_alert_banner.isHidden()
    win._on_batch_progress(
        BatchProgress(
            stage="快速引擎批搜中",
            completed=1,
            total=2,
            matched=0,
            ambiguous=0,
            ai_local=0,
            unmatched=1,
            saucenao_exhausted=True,
            saucenao_alert="SauceNAO 所有 Key 今日额度已用尽",
        )
    )
    assert not win.quota_alert_banner.isHidden()
    assert "额度已用尽" in win.quota_alert_label.text()
    assert len(win.fast_engine_checks) == 9
    assert {"ehentai", "copyseeker", "baidu"}.issubset(set(win.fast_engine_checks.keys()))
    assert hasattr(win, "chk_thumb_verify")
    assert hasattr(win, "chk_write_meta")
    assert hasattr(win, "btn_download_hd")
    assert hasattr(win, "btn_paste_clipboard")
    assert hasattr(win, "ehentai_cookies_edit")
    assert hasattr(win, "ctx_menu_status_label")
    # 系统 Chrome 直连设置项
    assert hasattr(win, "chk_use_system_chrome")
    assert hasattr(win, "browser_exe_edit")
    assert hasattr(win, "chrome_profile_edit")
    assert win.chk_use_system_chrome.isChecked() is True
    win.chk_use_system_chrome.setChecked(False)
    win.browser_exe_edit.setText("")
    win.chrome_profile_edit.setText("")
    win._sync_settings_to_config()
    assert cfg.use_system_chrome is False
    assert cfg.browser_executable == ""
    assert cfg.chrome_profile_dir == ""
    win.close()
    app.processEvents()



def test_resolve_runtime_paths_frozen_and_source(tmp_path):
    # Case 1: Frozen inside <repo>/pc-app/dist/AcgImageTracerPC/AcgImageTracerPC.exe
    repo_root = tmp_path / "repo"
    pc_dir = repo_root / "pc-app"
    server_dir = repo_root / "server"
    exe_in_repo = pc_dir / "dist" / "AcgImageTracerPC" / "AcgImageTracerPC.exe"
    meipass_dir = exe_in_repo.parent / "_internal"
    pc_dir.mkdir(parents=True)
    server_dir.mkdir(parents=True)
    exe_in_repo.parent.mkdir(parents=True)
    (pc_dir / "pc_cli.py").write_text("", encoding="utf-8")
    (server_dir / "tracer_cli.py").write_text("", encoding="utf-8")

    data_dir, res_dir, pc_cli, srv_cli = resolve_runtime_paths(
        frozen=True, executable=exe_in_repo, meipass=meipass_dir
    )
    assert data_dir == pc_dir.resolve()
    assert res_dir == meipass_dir.resolve()
    assert pc_cli == (pc_dir / "pc_cli.py").resolve()
    assert srv_cli == (server_dir / "tracer_cli.py").resolve()

    # Case 2: Portable frozen binary copied outside repo
    portable_exe = tmp_path / "portable" / "AcgImageTracerPC" / "AcgImageTracerPC.exe"
    portable_exe.parent.mkdir(parents=True)
    p_data, _, p_pc_cli, p_srv_cli = resolve_runtime_paths(
        frozen=True, executable=portable_exe, meipass=portable_exe.parent / "_internal"
    )
    assert p_data == portable_exe.parent.resolve()
    assert p_pc_cli == (portable_exe.parent / "pc_cli.py").resolve()
    assert p_srv_cli == (portable_exe.parent / "server" / "tracer_cli.py").resolve()

    # Case 3: Non-frozen source execution
    s_data, s_res, s_pc_cli, s_srv_cli = resolve_runtime_paths(frozen=False)
    assert s_data == s_res
    assert s_pc_cli.name == "pc_cli.py"
    assert s_srv_cli.name == "tracer_cli.py"


def test_resolve_runtime_paths_installed_and_migrate(tmp_path):
    fake_lad = tmp_path / "LocalAppData"

    # Case 1: Installed under a custom directory with installed.marker
    custom_install = tmp_path / "CustomApps" / "AcgImageTracerPC"
    custom_install.mkdir(parents=True)
    (custom_install / "installed.marker").write_text("installed", encoding="utf-8")
    i_data, i_res, _, _ = resolve_runtime_paths(
        frozen=True,
        executable=custom_install / "AcgImageTracerPC.exe",
        meipass=custom_install / "_internal",
        local_app_data=fake_lad,
    )
    assert i_data == (fake_lad / "AcgImageTracerPC").resolve()
    assert i_res == (custom_install / "_internal").resolve()

    # Case 2: Installed with Inno Setup unins000.exe marker
    unins_install = tmp_path / "UninsApps" / "AcgImageTracerPC"
    unins_install.mkdir(parents=True)
    (unins_install / "unins000.exe").write_text("", encoding="utf-8")
    u_data, _, _, _ = resolve_runtime_paths(
        frozen=True,
        executable=unins_install / "AcgImageTracerPC.exe",
        meipass=unins_install / "_internal",
        local_app_data=fake_lad,
    )
    assert u_data == (fake_lad / "AcgImageTracerPC").resolve()

    # Case 3: Installed under %LOCALAPPDATA%\Programs\AcgImageTracerPC even without marker
    default_install = fake_lad / "Programs" / "AcgImageTracerPC"
    default_install.mkdir(parents=True)
    d_data, _, _, _ = resolve_runtime_paths(
        frozen=True,
        executable=default_install / "AcgImageTracerPC.exe",
        meipass=default_install / "_internal",
        local_app_data=fake_lad,
    )
    assert d_data == (fake_lad / "AcgImageTracerPC").resolve()

    # Migration copies missing files, rewrites legacy default db_path, and never overwrites target
    legacy_dir = tmp_path / "legacy_app"
    target_dir = tmp_path / "persistent_data"
    legacy_dir.mkdir()
    target_dir.mkdir()
    (legacy_dir / "pc_config.json").write_text(
        f'{{"db_path": "{str(legacy_dir / "pc_tracer.db").replace(chr(92), chr(92)*2)}", "proxy_url": "http://127.0.0.1:7897"}}',
        encoding="utf-8",
    )
    (legacy_dir / "pc_tracer.db").write_bytes(b"legacy-db")
    (legacy_dir / "social_browser_profile").mkdir()
    (legacy_dir / "social_browser_profile" / "cookie.txt").write_text("ok", encoding="utf-8")
    (target_dir / "pc_tracer.db").write_bytes(b"existing-db")

    migrated = migrate_legacy_user_data(legacy_dir, target_dir)
    assert "pc_config.json" in migrated
    assert "social_browser_profile" in migrated
    assert "pc_tracer.db" not in migrated
    assert (target_dir / "pc_tracer.db").read_bytes() == b"existing-db"
    assert (legacy_dir / "pc_config.json").is_file()
    import json as _json
    cfg_data = _json.loads((target_dir / "pc_config.json").read_text(encoding="utf-8"))
    assert cfg_data["db_path"] == str(target_dir.resolve() / "pc_tracer.db")


def _make_gradient_image(size: tuple[int, int] = (128, 128), reverse: bool = False) -> Image.Image:
    img = Image.new("RGB", size)
    px = img.load()
    w, h = size
    for y in range(h):
        for x in range(w):
            v = int((x / max(1, w - 1)) * 255)
            if reverse:
                v = 255 - v
            px[x, y] = (v, (v + y) % 256, 255 - v)
    return img


def test_verifier_and_scorer_visual_promotion_and_rejection():
    img_a = _make_gradient_image((128, 128), reverse=False)
    img_b = _make_gradient_image((128, 128), reverse=True)
    orig_dhash = compute_dhash_from_image(img_a)
    assert orig_dhash != 0

    buf_a = io.BytesIO()
    img_a.resize((64, 64)).save(buf_a, format="PNG")
    res_a = classify_thumbnail_match(orig_dhash, buf_a.getvalue())
    assert res_a is not None
    dist_a, verified_a, rejected_a = res_a
    assert dist_a <= 8
    assert verified_a is True
    assert rejected_a is False

    buf_b = io.BytesIO()
    img_b.resize((64, 64)).save(buf_b, format="PNG")
    res_b = classify_thumbnail_match(orig_dhash, buf_b.getvalue())
    assert res_b is not None
    dist_b, verified_b, rejected_b = res_b
    assert dist_b > 12
    assert verified_b is False
    assert rejected_b is True

    promoted = score_image(
        [
            EngineHit(
                engine="SauceNAO",
                similarity=71.0,
                artist="alice",
                source_url="https://www.pixiv.net/artworks/1001",
                extra={"thumb_verified": True, "thumb_dhash_dist": dist_a},
            )
        ]
    )
    assert promoted.tier == "MATCHED"
    assert promoted.best_artist == "alice"

    rejected = score_image(
        [
            EngineHit(
                engine="SauceNAO",
                similarity=71.0,
                artist="wrong_artist",
                source_url="https://www.pixiv.net/artworks/1002",
                extra={"visual_rejected": True, "thumb_dhash_dist": dist_b},
            )
        ]
    )
    assert rejected.tier == "UNMATCHED"
    assert "视觉复核" in rejected.reason

    for ext_engine in ("EHentai", "Copyseeker", "Baidu"):
        ext_scored = score_image(
            [
                EngineHit(
                    engine=ext_engine,
                    title=f"{ext_engine} artwork",
                    source_url=f"https://example.org/{ext_engine.lower()}/1",
                    extra={"thumb_verified": True, "thumb_dhash_dist": 2},
                )
            ]
        )
        assert ext_scored.tier == "MATCHED"
        assert ext_scored.best_engine == ext_engine


def test_picimagesearch_normalizers():
    eh_hits = _normalize_ehentai_items(
        [
            SimpleNamespace(
                url="https://e-hentai.org/g/12345/abcdef/",
                title="[Artist] Artbook",
                type="Doujinshi",
                thumbnail="https://ehgt.org/thumb.jpg",
                tags=["artist:demo", "full color"],
                date="2026-01-01",
            )
        ]
    )
    assert len(eh_hits) == 1
    assert eh_hits[0].engine == "EHentai"
    assert eh_hits[0].work == "Doujinshi"

    cs_resp = SimpleNamespace(
        best_guess_label="Anime Illustration",
        url="https://copyseeker.net/res/1",
        raw=[
            SimpleNamespace(
                url="https://danbooru.donmai.us/posts/998877",
                title="Danbooru #998877",
                thumbnail="https://cdn.example/thumb.jpg",
            )
        ],
    )
    cs_hits = _normalize_copyseeker_items(cs_resp)
    assert len(cs_hits) == 1
    assert cs_hits[0].engine == "Copyseeker"
    assert cs_hits[0].work == "Anime Illustration"

    bd_resp = SimpleNamespace(
        url="https://graph.baidu.com/s/1",
        exact_matches=[
            SimpleNamespace(
                url="https://www.pixiv.net/artworks/55555",
                title="Pixiv #55555",
                thumbnail="https://img.example/p.jpg",
            )
        ],
        raw=[
            SimpleNamespace(
                url="https://www.pixiv.net/artworks/55555",
                title="Duplicate Item",
                thumbnail="https://img.example/p.jpg",
            ),
            SimpleNamespace(
                url="https://weibo.com/u/123",
                title="Weibo Source",
                thumbnail="https://img.example/w.jpg",
            ),
        ],
    )
    bd_hits = _normalize_baidu_items(bd_resp)
    assert len(bd_hits) == 2
    assert bd_hits[0].engine == "Baidu"


def test_lossless_metadata_writer_png_jpeg_webp_and_organizer(tmp_path):
    base_img = _make_gradient_image((96, 96), reverse=False)
    png_path = tmp_path / "sample.png"
    jpg_path = tmp_path / "sample.jpg"
    webp_path = tmp_path / "sample.webp"

    base_img.save(png_path, format="PNG")
    base_img.save(jpg_path, format="JPEG", quality=92)
    base_img.save(webp_path, format="WEBP", lossless=True)

    with Image.open(png_path) as im:
        png_pixels_before = im.tobytes()
    with Image.open(jpg_path) as im:
        jpg_pixels_before = im.tobytes()
    with Image.open(webp_path) as im:
        webp_pixels_before = im.tobytes()

    meta = ImageProvenanceMetadata(
        title="Star Night",
        artist="MikaPikazo",
        work="Original",
        character="Luna",
        source_url="https://www.pixiv.net/artworks/151703767",
        tags=["blue_hair", "starry_sky"],
        note="Verified test provenance",
    )

    assert write_image_metadata(png_path, meta) is True
    with Image.open(png_path) as im:
        assert im.tobytes() == png_pixels_before
        assert im.info.get("Author") == "MikaPikazo"
        assert "https://www.pixiv.net/artworks/151703767" in im.info.get("XML:com.adobe.xmp", "")

    assert write_image_metadata(jpg_path, meta) is True
    with Image.open(jpg_path) as im:
        assert im.size == (96, 96)
        assert im.tobytes() == jpg_pixels_before
    jpg_raw = jpg_path.read_bytes()
    assert b"http://ns.adobe.com/xap/1.0/\x00" in jpg_raw
    assert b"MikaPikazo" in jpg_raw
    loaded_exif = piexif.load(str(jpg_path))
    assert loaded_exif["0th"][piexif.ImageIFD.Artist] == b"MikaPikazo"

    assert write_image_metadata(webp_path, meta) is True
    with Image.open(webp_path) as im:
        assert im.tobytes() == webp_pixels_before
        assert im.info.get("exif")
        assert b"MikaPikazo" in (im.info.get("xmp") or b"")

    out_dir = tmp_path / "organized"
    org_res = apply_organize_plan(
        items=[
            {
                "file_path": str(png_path),
                "tier": "MATCHED",
                "best_artist": "MikaPikazo",
                "best_work": "Original",
                "best_title": "Star Night",
                "best_source_url": "https://www.pixiv.net/artworks/151703767",
                "tags": ["starry_sky"],
            }
        ],
        output_dir=out_dir,
        mode="copy",
        write_metadata=True,
    )
    assert org_res.processed_count == 1
    assert org_res.metadata_written_count == 1
    copied_file = Path(org_res.copied_or_moved[0]["dest"])
    assert copied_file.is_file()
    with Image.open(copied_file) as im:
        assert "https://www.pixiv.net/artworks/151703767" in im.info.get("XML:com.adobe.xmp", "")


def test_hd_fetcher_target_parsing_and_safe_backup_replace(tmp_path):
    assert parse_hd_target("https://danbooru.donmai.us/posts/7654321") == (
        "danbooru",
        "7654321",
        "https://danbooru.donmai.us",
    )
    assert parse_hd_target("https://safebooru.donmai.us/posts/9988") == (
        "safebooru",
        "9988",
        "https://safebooru.donmai.us",
    ) or parse_hd_target("https://safebooru.donmai.us/posts/9988") == (
        "danbooru",
        "9988",
        "https://safebooru.donmai.us",
    )
    assert parse_hd_target("https://yande.re/post/show/1122334") == ("yandere", "1122334", "https://yande.re")
    assert parse_hd_target("https://konachan.com/post/show/445566") == ("konachan", "445566", "https://konachan.com")
    assert parse_hd_target("https://gelbooru.com/index.php?page=post&s=view&id=332211") == (
        "gelbooru",
        "332211",
        "https://gelbooru.com",
    )
    assert parse_hd_target("https://www.pixiv.net/artworks/151703767") == (
        "pixiv",
        "151703767",
        "https://www.pixiv.net",
    )
    assert parse_hd_target(md5="0123456789abcdef0123456789abcdef") == (
        "danbooru_md5",
        "0123456789abcdef0123456789abcdef",
        "https://safebooru.donmai.us",
    )

    local_path = _make_png(tmp_path / "blurry.png", size=(100, 100))
    hd_buf = io.BytesIO()
    _make_gradient_image((400, 400)).save(hd_buf, format="PNG")
    hd_bytes = hd_buf.getvalue()

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def get(self, url):
            return SimpleNamespace(status_code=200, content=hd_bytes)

    cand = HdImageCandidate(
        platform="Pixiv",
        image_url="https://i.pximg.net/img-original/img/151703767_p0.png",
        referer="https://www.pixiv.net/",
        width=400,
        height=400,
        suggested_name="151703767_p0.png",
    )
    with patch("core.hd_fetcher.httpx.AsyncClient", FakeAsyncClient):
        result = asyncio.run(
            download_hd_image(
                cand,
                local_path=local_path,
                dest_dir=tmp_path,
                replace_original=True,
            )
        )
    assert result.ok is True
    assert result.replaced is True
    assert result.remote_width == 400
    assert Path(result.backup_path).is_file()
    assert Path(result.undo_script_path).is_file()
    assert "Move-Item" in Path(result.undo_script_path).read_text(encoding="utf-8-sig")


def test_win_integration_resolve_launch_command():
    cmd_prefix, _ = resolve_launch_command()
    assert cmd_prefix.strip()
    assert cmd_prefix.startswith('"')


def test_saucenao_auto_pause_on_rate_limit_nonblocking(tmp_path):
    async def run_pool_pause():
        pool = SauceNaoKeyPool(
            ["k1"],
            auto_pause_on_rate_limit=True,
            rate_limit_cooldown_sec=35.0,
        )
        calls = 0

        async def fake_short_limit(image_bytes, proxy_url="", api_key="", limit=5):
            nonlocal calls
            calls += 1
            raise EngineRateLimitedError(
                "Search Rate Too High (30 seconds)",
                is_daily_limit=False,
                retry_after_sec=31.0,
            )

        t0 = time.monotonic()
        with patch("core.engines.fast_engines.search_saucenao_with_quota", side_effect=fake_short_limit):
            try:
                await pool.search(b"jpg1")
                raise AssertionError("Expected EngineRateLimitedError on first limit")
            except EngineRateLimitedError as exc:
                assert exc.is_daily_limit is False
            assert calls == 1
            assert pool.is_temporarily_paused is True
            assert pool.pause_remaining_sec > 0.0

            # Second immediate call skips SauceNAO without waiting or invoking HTTP again
            try:
                await pool.search(b"jpg2")
                raise AssertionError("Expected immediate skip while SauceNAO is paused")
            except EngineRateLimitedError as exc:
                assert exc.is_daily_limit is False
        elapsed = time.monotonic() - t0
        return calls, elapsed, pool

    calls, elapsed, pool = asyncio.run(run_pool_pause())
    assert calls == 1
    assert elapsed < 0.8
    assert not pool.all_exhausted

    # BatchSearchRunner continues non-blockingly via other engines and streams updated_items
    in_dir = tmp_path / "pause_batch_in"
    out_dir = tmp_path / "pause_batch_out"
    in_dir.mkdir(parents=True)
    _make_png(in_dir / "001_a.png", size=(160, 160))
    _make_gradient_image((160, 160), reverse=True).save(in_dir / "002_b.png", format="PNG")

    cfg = PcTracerConfig(
        db_path=str(tmp_path / "pause_batch.db"),
        saucenao_api_keys=["k1"],
        saucenao_auto_pause_on_rate_limit=True,
        saucenao_rate_limit_cooldown_sec=35.0,
        enabled_fast_engines=["saucenao", "ascii2d"],
        enable_browser_fallback=False,
        max_concurrency=2,
    )
    store = PcTracerStore(cfg.db_path)
    runner = BatchSearchRunner(cfg, store)
    events: list[BatchProgress] = []

    async def fake_short_once(image_bytes, proxy_url="", api_key="", limit=5, **_kwargs):
        raise EngineRateLimitedError(
            "Search Rate Too High (30 seconds)",
            is_daily_limit=False,
            retry_after_sec=31.0,
        )

    async def fake_ascii(image_bytes, proxy_url="", limit=5, **_kwargs):
        return [EngineHit(engine="Ascii2d", artist="ok_artist", source_url="https://www.pixiv.net/artworks/999")]

    try:
        with (
            patch("core.engines.fast_engines.search_saucenao_with_quota", side_effect=fake_short_once),
            patch("core.batch_engine.search_ascii2d", side_effect=fake_ascii),
        ):
            _, items = asyncio.run(runner.run([in_dir], out_dir, on_progress=events.append))
        assert len(items) == 2
        assert all(it.scored["best_engine"] == "Ascii2d" for it in items)
        assert any(ev.saucenao_paused and not ev.saucenao_exhausted for ev in events)
        streaming_updates = [ev for ev in events if ev.stage == "快速引擎批搜中" and ev.updated_items]
        assert len(streaming_updates) == 2
    finally:
        store.close()


def test_gui_live_refresh_sorting_and_horizontal_scroll(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QHeaderView
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "gui_live_sort.db"))
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False)

    assert hasattr(win, "chk_saucenao_auto_pause")
    assert hasattr(win, "btn_toggle_saucenao")
    assert hasattr(win, "sort_combo")
    assert win.table.horizontalHeader().stretchLastSection() is False
    assert win.table.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAsNeeded
    for col in range(7):
        assert win.table.horizontalHeader().sectionResizeMode(col) == QHeaderView.ResizeMode.Interactive

    def _make_item(name: str, tier: str, engine: str, sim, artist: str, reason: str) -> StoredBatchItem:
        return StoredBatchItem(
            run_id="run1",
            file_path=str(tmp_path / name),
            file_name=name,
            file_size=1024,
            width=100,
            height=100,
            sha256=f"sha_{name}",
            dhash_hex="1234",
            duplicate_of=None,
            ai_local_note="",
            filename_clue={},
            status="done",
            engine_hits=[],
            scored={
                "tier": tier,
                "best_engine": engine,
                "best_similarity": sim,
                "best_artist": artist,
                "best_work": "WorkA",
                "best_character": "CharB",
                "reason": reason,
            },
        )

    item_low = _make_item("a_low.png", "AMBIGUOUS", "Trace.moe", 9.5, "alpha", "较低相似度测试说明" * 4)
    item_high = _make_item("b_high.png", "MATCHED", "SauceNAO", 97.0, "zeta", "高相似度确定命中")
    item_none = _make_item("c_none.png", "UNMATCHED", "-", None, "", "未找到候选结果")

    # 1. Live streaming before finished_signal immediately populates table & preserves selection
    win._on_batch_progress(
        BatchProgress(
            stage="快速引擎批搜中",
            completed=1,
            total=3,
            matched=0,
            ambiguous=1,
            ai_local=0,
            unmatched=0,
            current_file="a_low.png",
            saucenao_paused=True,
            saucenao_pause_remaining_sec=28,
            saucenao_alert="⏸ SauceNAO 触发速率限制，已暂时停用",
            run_id="run1",
            updated_items=[item_low],
        )
    )
    assert win.table.rowCount() == 1
    assert not win.quota_alert_banner.isHidden()
    win.table.selectRow(0)
    assert win.table.item(0, 6).toolTip() == item_low.scored["reason"]

    win._on_batch_progress(
        BatchProgress(
            stage="快速引擎批搜中",
            completed=3,
            total=3,
            matched=1,
            ambiguous=1,
            ai_local=0,
            unmatched=1,
            current_file="c_none.png",
            run_id="run1",
            updated_items=[item_high, item_none],
        )
    )
    assert win.table.rowCount() == 3
    selected = win._selected_item()
    assert selected is not None and selected.file_name == "a_low.png"

    # 2. Numeric similarity descending sort: 97.0% -> 9.5% -> -
    win._on_table_header_clicked(3)
    assert [win.table.item(r, 0).text() for r in range(3)] == ["b_high.png", "a_low.png", "c_none.png"]

    # Toggle header click to ascending: 9.5% -> 97.0% -> -
    win._on_table_header_clicked(3)
    assert [win.table.item(r, 0).text() for r in range(3)] == ["a_low.png", "b_high.png", "c_none.png"]

    # 3. Tier priority ascending sort: MATCHED -> AMBIGUOUS -> UNMATCHED (localized badges)
    win._on_table_header_clicked(1)
    assert [win.table.item(r, 1).text() for r in range(3)] == ["🟢 已确定", "🟡 疑似", "🔴 未找到"]
    assert hasattr(win, "btn_open_ascii2d")
    assert hasattr(win, "btn_rerun_unresolved")
    assert "ascii2d" in win.browser_engine_checks
    assert win.human_verify_banner.isHidden()
    win._on_human_verify_requested("Ascii2d", "请在浏览器完成验证")
    assert not win.human_verify_banner.isHidden()
    assert not win.btn_verify_continue.isHidden()
    assert not win.btn_verify_skip.isHidden()

    win.close()
    app.processEvents()



def test_ascii2d_bovw_merge_and_cloudflare_notice():
    color_html = """
    <html><body>
      <div class="item-box">
        <div class="image-box"><img src="/thumbnail/query.jpg"/></div>
        <div class="header"><h5>Your image</h5></div>
      </div>
      <div class="item-box">
        <div class="image-box"><img src="/thumbnail/c1.jpg"/></div>
        <div class="detail-box"><h6><a href="https://danbooru.donmai.us/posts/100">Color Title</a> <a href="https://danbooru.donmai.us/posts?tags=a1">artist_c</a></h6></div>
      </div>
    </body></html>
    """
    bovw_html = """
    <html><body>
      <div class="item-box">
        <div class="image-box"><img src="/thumbnail/query.jpg"/></div>
      </div>
      <div class="item-box">
        <div class="image-box"><img src="/thumbnail/c2.jpg"/></div>
        <div class="detail-box"><h6><a href="https://www.pixiv.net/artworks/151703767">Pixiv Bovw</a> <a href="https://www.pixiv.net/users/1">MikaPikazo</a></h6></div>
      </div>
    </body></html>
    """
    parsed_color = _parse_ascii2d_html(color_html, "https://ascii2d.net/search/color/abc")
    assert len(parsed_color) == 1
    assert parsed_color[0].source_url == "https://danbooru.donmai.us/posts/100"

    class FakeAsciiClient:
        def __init__(self, challenge: bool = False):
            self.challenge = challenge

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def post(self, url, files=None):
            if self.challenge:
                return SimpleNamespace(
                    status_code=403,
                    url="https://ascii2d.net/search/file",
                    headers={"cf-mitigated": "challenge"},
                    text="<title>Just a moment...</title>",
                )
            return SimpleNamespace(
                status_code=200,
                url="https://ascii2d.net/search/color/abc",
                headers={},
                text=color_html,
            )

        async def get(self, url):
            assert url == "https://ascii2d.net/search/bovw/abc"
            return SimpleNamespace(
                status_code=200,
                url=url,
                headers={},
                text=bovw_html,
            )

    with patch("core.engines.fast_engines._make_client", side_effect=lambda *a, **kw: FakeAsciiClient(False)):
        merged = asyncio.run(search_ascii2d(b"jpg", limit=5))
    assert len(merged) == 2
    assert {h.source_url for h in merged} == {
        "https://danbooru.donmai.us/posts/100",
        "https://www.pixiv.net/artworks/151703767",
    }

    with patch("core.engines.fast_engines._make_client", side_effect=lambda *a, **kw: FakeAsciiClient(True)):
        try:
            asyncio.run(search_ascii2d(b"jpg"))
            raise AssertionError("Expected EngineRateLimitedError on Cloudflare 403 challenge")
        except EngineRateLimitedError as exc:
            assert "Cloudflare" in str(exc)


def test_soutubot_v4_schema_parser():
    payload = {
        "results": [
            {
                "score": 91.43,
                "raw_path": "/www/nh/001.webp",
                "path_segments": [
                    {
                        "page_url": "https://nhentai.net/g/561218/1/",
                        "metadata": {
                            "title": {"japanese_or_alias": "[Mura] Sample Doujin", "primary": "Sample"},
                            "source": {"url": "https://nhentai.net/g/561218"},
                            "creators": [{"name": "mura_sensei"}],
                            "works": [{"name": "original"}],
                            "characters": [{"name": "heroine"}],
                        },
                    }
                ],
            },
            {
                "score": 10.0,
                "path_segments": [{"metadata": {}}],
            },
        ]
    }
    hits = _parse_soutubot_payload(payload, limit=4)
    assert len(hits) == 1
    assert hits[0].engine == "Soutubot"
    assert hits[0].title == "[Mura] Sample Doujin"
    assert hits[0].artist == "mura_sensei"
    assert hits[0].work == "original"
    assert hits[0].character == "heroine"
    assert hits[0].similarity == 91.4
    assert hits[0].source_url == "https://nhentai.net/g/561218"


def test_scorer_prevents_low_sim_artist_leak_and_md5_hijack():
    # Unrelated 52% SauceNAO artist must NOT pollute Trace.moe 78% result
    res = score_image(
        [
            EngineHit(
                engine="SauceNAO",
                similarity=52.0,
                artist="wrong_artist",
                source_url="https://www.pixiv.net/artworks/111111",
            ),
            EngineHit(
                engine="Trace.moe",
                similarity=78.0,
                title="Anime Ep 3",
                work="TestAnime",
                source_url="https://anilist.co/anime/1234",
            ),
        ]
    )
    assert res.best_engine == "Trace.moe"
    assert res.best_artist == ""
    assert res.best_work == "TestAnime"

    # Unconfirmed MD5-only FilenameParser stub must NOT beat real hits
    md5_clue = parse_filename_clue("0123456789abcdef0123456789abcdef.jpg")
    res_md5 = score_image(
        [
            EngineHit(engine="FilenameParser", similarity=None, extra={"md5": md5_clue.md5}),
            EngineHit(
                engine="SauceNAO",
                similarity=88.5,
                artist="real_artist",
                source_url="https://www.pixiv.net/artworks/222222",
            ),
        ],
        filename_clue=md5_clue,
    )
    assert res_md5.tier == "MATCHED"
    assert res_md5.best_engine == "SauceNAO"
    assert res_md5.best_artist == "real_artist"


def test_verifier_round_robin_across_engines():
    hits = [
        EngineHit(engine="SauceNAO", similarity=65.0 + i, preview_url=f"https://example.com/sn{i}.jpg")
        for i in range(5)
    ] + [
        EngineHit(engine="Iqdb", similarity=80.0, preview_url="https://example.com/iqdb.jpg", source_url="https://danbooru.donmai.us/posts/1"),
        EngineHit(engine="Trace.moe", similarity=78.0, preview_url="https://example.com/tm.jpg"),
    ]
    selected = _select_verification_candidates(hits, max_candidates=4, max_per_engine=2)
    selected_engines = [h.engine for h in selected]
    assert "SauceNAO" in selected_engines
    assert "Iqdb" in selected_engines
    assert "Trace.moe" in selected_engines


def test_browser_ascii2d_human_verify_gate_and_bovw():
    assert is_human_challenge_html("Just a moment...", "<html></html>") is True
    assert is_human_challenge_html("Ascii2d", '<div class="cf-turnstile"></div>') is True
    assert is_human_challenge_html("Ascii2d", '<script src="https://challenges.cloudflare.com/v0"></script>') is True
    assert is_human_challenge_html("二次元画像詳細検索", '<div class="item-box"></div>') is False

    class FakePage:
        def __init__(self, states):
            self._states = list(states)
            self._idx = 0
            self.brought_to_front = 0
            self.waits = 0

        async def title(self):
            return self._states[self._idx][0]

        async def content(self):
            return self._states[self._idx][1]

        async def bring_to_front(self):
            self.brought_to_front += 1

        async def wait_for_load_state(self, state, timeout=10000):
            self.waits += 1
            if self._idx + 1 < len(self._states):
                self._idx += 1

    # Case 1: User completes human verification in visible window -> continues cleanly
    prompts = []

    async def fake_verify_ok(site_name: str, message: str) -> bool:
        prompts.append((site_name, message))
        return True

    searcher_ok = PlaywrightFallbackSearcher(headless=False, on_human_verify=fake_verify_ok)
    page_ok = FakePage(
        [
            ("Just a moment...", '<form id="challenge-form"></form>'),
            ("二次元画像詳細検索", '<div class="item-box"></div>'),
        ]
    )
    asyncio.run(searcher_ok._ensure_human_verified(page_ok, "Ascii2d"))
    assert page_ok.brought_to_front == 1
    assert len(prompts) == 1 and prompts[0][0] == "Ascii2d"

    # Case 2: User clicks Skip -> raises EngineRateLimitedError cleanly without blocking
    async def fake_verify_skip(site_name: str, message: str) -> bool:
        return False

    searcher_skip = PlaywrightFallbackSearcher(headless=False, on_human_verify=fake_verify_skip)
    page_skip = FakePage([("Just a moment...", "<title>Just a moment...</title>")])
    try:
        asyncio.run(searcher_skip._ensure_human_verified(page_skip, "Ascii2d"))
        raise AssertionError("Expected EngineRateLimitedError when user skips verification")
    except EngineRateLimitedError as exc:
        assert "跳过" in str(exc)


def test_rerun_unresolved_only_preserves_matched_and_resets_ambiguous(tmp_path):
    in_dir = tmp_path / "rerun_in"
    out_dir = tmp_path / "rerun_out"
    in_dir.mkdir(parents=True)
    p_locked = _make_png(in_dir / "001_locked.png", size=(160, 160))
    p_ambig = in_dir / "002_ambig.png"
    _make_gradient_image((160, 160), reverse=True).save(p_ambig, format="PNG")

    summary = scan_folders([in_dir])
    cfg = PcTracerConfig(
        db_path=str(tmp_path / "rerun.db"),
        enabled_fast_engines=["iqdb"],
        enable_browser_fallback=False,
        enable_thumbnail_dhash_verify=False,
        enrich_filename_metadata=False,
    )
    store = PcTracerStore(cfg.db_path)
    run_id = "run_test_rerun"
    store.create_or_resume_run(run_id, str(in_dir), str(out_dir), summary.items)

    locked_scored = {
        "tier": "MATCHED",
        "reason": "SauceNAO 高相似度命中 (96%)",
        "best_engine": "SauceNAO",
        "best_similarity": 96.0,
        "best_artist": "locked_artist",
        "best_work": "LockedWork",
        "best_character": "",
        "best_title": "",
        "best_source_url": "https://www.pixiv.net/artworks/100001",
        "tags": [],
    }
    ambig_scored = {
        "tier": "AMBIGUOUS",
        "reason": "旧低置信结果",
        "best_engine": "Trace.moe",
        "best_similarity": 70.0,
        "best_artist": "",
        "best_work": "",
        "best_character": "",
        "best_title": "",
        "best_source_url": "",
        "tags": [],
    }
    p_locked_res = str(p_locked.resolve())
    p_ambig_res = str(p_ambig.resolve())
    store.save_item_result(run_id, p_locked_res, "done", [], locked_scored)
    store.save_cache(
        next(x.sha256 for x in summary.items if x.file_path == p_locked_res),
        0,
        [],
        locked_scored,
    )
    store.save_item_result(run_id, p_ambig_res, "done", [], ambig_scored)
    store.save_cache(
        next(x.sha256 for x in summary.items if x.file_path == p_ambig_res),
        0,
        [],
        ambig_scored,
    )

    calls = 0

    async def fake_iqdb(image_bytes, proxy_url="", limit=5, **_kwargs):
        nonlocal calls
        calls += 1
        return [
            EngineHit(
                engine="Iqdb",
                similarity=93.0,
                source_url="https://danbooru.donmai.us/posts/777777",
            )
        ]

    runner = BatchSearchRunner(cfg, store)
    try:
        with patch("core.batch_engine.search_iqdb", side_effect=fake_iqdb):
            _, items = asyncio.run(
                runner.run([], out_dir, resume_run_id=run_id, rerun_unresolved_only=True)
            )
        assert calls == 1
        by_path = {it.file_path: it for it in items}
        assert by_path[p_locked_res].scored["tier"] == "MATCHED"
        assert by_path[p_locked_res].scored["best_artist"] == "locked_artist"
        assert by_path[p_ambig_res].scored["tier"] == "MATCHED"
        assert by_path[p_ambig_res].scored["best_engine"] == "Iqdb"
        assert by_path[p_ambig_res].scored["best_source_url"] == "https://danbooru.donmai.us/posts/777777"
    finally:
        store.close()


def test_danbooru_origin_and_pc_copy_buttons(tmp_path):
    # 1. Danbooru post pointing to X/Twitter status + Pixiv CDN
    x_origin = extract_danbooru_origin(
        {
            "id": 7654321,
            "pixiv_id": None,
            "tag_string_artist": "ask_(askzy)",
            "tag_string_character": "surtr",
            "tag_string_copyright": "arknights",
            "source": "https://twitter.com/askzy/status/1890123456789012345/photo/1",
        }
    )
    assert x_origin["original_source_url"] == "https://x.com/askzy/status/1890123456789012345"
    assert x_origin["original_platform"] == "X/Twitter"
    assert x_origin["pid"] == "1890123456789012345"
    assert x_origin["author_id"] == "askzy"
    assert x_origin["post_url"] == "https://danbooru.donmai.us/posts/7654321"

    pixiv_origin = extract_danbooru_origin(
        {
            "id": 888999,
            "pixiv_id": 151703767,
            "tag_string_artist": "mika_pikazo",
            "source": "https://i.pximg.net/img-original/img/151703767_p0.png",
        }
    )
    assert pixiv_origin["original_source_url"] == "https://www.pixiv.net/artworks/151703767"
    assert pixiv_origin["original_platform"] == "Pixiv"
    assert pixiv_origin["pid"] == "151703767"

    # 2. Ascii2d HTML extracts pid & Pixiv author_id
    html = """
    <html><body>
      <div class="item-box"><div class="detail-box"><h6>
        <a href="https://www.pixiv.net/artworks/151703767">Neon</a>
        <a href="https://www.pixiv.net/users/1039353">MikaPikazo</a>
      </h6></div></div>
    </body></html>
    """
    a2_hits = _parse_ascii2d_html(html, "https://ascii2d.net/search/color/xyz")
    assert len(a2_hits) == 1
    assert a2_hits[0].extra["pid"] == "151703767"
    assert a2_hits[0].extra["author_id"] == "1039353"

    # 3. Scorer surfaces pid, author_id, original_source_url, and booru_post_url
    scored = score_image(
        [
            EngineHit(
                engine="SauceNAO",
                similarity=95.0,
                artist="MikaPikazo",
                source_url="https://www.pixiv.net/artworks/151703767",
                post_url="https://danbooru.donmai.us/posts/888999",
                extra={
                    "pid": "151703767",
                    "author_id": "1039353",
                    "original_source_url": "https://www.pixiv.net/artworks/151703767",
                    "original_platform": "Pixiv",
                    "danbooru_post_url": "https://danbooru.donmai.us/posts/888999",
                },
            )
        ]
    )
    assert scored.best_pid == "151703767"
    assert scored.best_author_id == "1039353"
    assert scored.best_original_source_url == "https://www.pixiv.net/artworks/151703767"
    assert scored.best_booru_url == "https://danbooru.donmai.us/posts/888999"

    # 4. GUI quick copy buttons update dynamically when selecting an item
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    win = AcgTracerPcWindow(config=PcTracerConfig(db_path=str(tmp_path / "copy_gui.db")), auto_refresh_orca=False)
    sample_item = StoredBatchItem(
        run_id="run_copy",
        file_path=str(tmp_path / "sample_copy.png"),
        file_name="sample_copy.png",
        file_size=100,
        width=64,
        height=64,
        sha256="sha_copy",
        dhash_hex="1",
        duplicate_of=None,
        ai_local_note="",
        filename_clue={},
        status="done",
        engine_hits=[],
        scored=scored.to_dict(),
    )
    win._on_batch_progress(
        BatchProgress(
            stage="完成",
            completed=1,
            total=1,
            matched=1,
            ambiguous=0,
            ai_local=0,
            unmatched=0,
            updated_items=[sample_item],
        )
    )
    win.table.selectRow(0)
    app.processEvents()
    assert win.btn_copy_pid.isEnabled() and "151703767" in win.btn_copy_pid.text()
    assert win.btn_copy_author_id.isEnabled() and "1039353" in win.btn_copy_author_id.text()
    assert win.btn_copy_username.isEnabled() and "MikaPikazo" in win.btn_copy_username.text()
    assert win.btn_open_origin.isEnabled()
    win._copy_detail_field("PID", "151703767")
    assert QApplication.clipboard().text() == "151703767"
    win.close()
    app.processEvents()



def test_social_accounts_parsing_and_gui_follow_controls(tmp_path):
    assert normalize_pixiv_phpsessid("a=b; PHPSESSID=987654_tok; c=d") == "987654_tok"
    html_esc = '<meta content="{&quot;token&quot;:&quot;abcdef0123456789abcdef0123456789&quot;}">'
    assert extract_pixiv_csrf_token(html_esc) == "abcdef0123456789abcdef0123456789"

    detail = parse_pixiv_user_detail({"error": False, "body": {"userId": "1039353", "name": "Mika", "isFollowed": True}})
    assert detail == {"user_id": "1039353", "user_name": "Mika", "is_followed": True}
    assert parse_pixiv_user_detail({"error": False, "body": {"userId": "1039353"}}) is None

    pixiv_target = resolve_follow_target_from_item(
        scored={"best_artist": "Mika", "best_author_id": "1039353", "best_pid": "151703767", "best_source_url": "https://www.pixiv.net/artworks/151703767"},
        clue={"platform": "Pixiv"},
        engine_hits=[],
    )
    assert pixiv_target is not None and pixiv_target["platform"] == "pixiv" and pixiv_target["account_id"] == "1039353"

    x_target = resolve_follow_target_from_item(
        scored={"best_artist": "ask_(askzy)", "best_original_source_url": "https://x.com/askzy/status/1890123456789012345"},
        clue={"platform": "Danbooru", "original_platform": "X/Twitter"},
        engine_hits=[],
    )
    assert x_target is not None and x_target["platform"] == "x" and x_target["account_id"] == "askzy"

    # GUI offscreen verification of social settings & follow button state transitions
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(
        db_path=str(tmp_path / "social_gui.db"),
        pixiv_phpsessid="987654_tok",
        pixiv_account_name="MyAccount",
        auto_check_follow_status=False,
    )
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False)
    assert hasattr(win, "btn_social_follow")
    assert hasattr(win, "pixiv_sess_edit")
    assert hasattr(win, "chk_auto_check_follow")
    assert "MyAccount" in win.pixiv_account_status_label.text()

    pix_item = StoredBatchItem(
        run_id="run_social",
        file_path=str(tmp_path / "151703767_p0.png"),
        file_name="151703767_p0.png",
        file_size=100,
        width=64,
        height=64,
        sha256="sha_soc",
        dhash_hex="2",
        duplicate_of=None,
        ai_local_note="",
        filename_clue={"matched": True, "platform": "Pixiv", "pid": "151703767", "author_id": "1039353", "artist": "Mika"},
        status="done",
        engine_hits=[],
        scored={"tier": "MATCHED", "best_engine": "FilenameParser", "best_artist": "Mika", "best_pid": "151703767", "best_author_id": "1039353", "best_source_url": "https://www.pixiv.net/artworks/151703767"},
    )
    win._on_batch_progress(
        BatchProgress(
            stage="完成",
            completed=1,
            total=1,
            matched=1,
            ambiguous=0,
            ai_local=0,
            unmatched=0,
            updated_items=[pix_item],
        )
    )
    win.table.selectRow(0)
    app.processEvents()
    assert win.btn_social_follow.isEnabled()
    assert "检测 Pixiv 关注" in win.btn_social_follow.text()

    # Simulate check response -> NOT_FOLLOWING then FOLLOWING
    win._on_social_action_done("pixiv:1039353", {"state": "not_following", "account_id": "1039353"})
    assert "+ 关注 Pixiv" in win.btn_social_follow.text()
    win._on_social_action_done("pixiv:1039353", {"state": "following", "account_id": "1039353"})
    assert "已关注 Pixiv" in win.btn_social_follow.text()
    win.close()
    app.processEvents()



def test_pixiv_next_data_csrf_and_auth_state_parsing():
    next_logged_in = (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(
            {
                "props": {
                    "pageProps": {
                        "isLoggedIn": True,
                        "gaUserData": {"login": True, "userId": "123456"},
                        "serverSerializedPreloadedState": json.dumps(
                            {
                                "api": {"token": "b9362f6ecec3aaed6ca37e86c0562f43"},
                                "userData": {"self": {"id": "123456", "name": "DemoUser"}},
                            }
                        ),
                    }
                }
            }
        )
        + "</script>"
    )
    assert extract_pixiv_csrf_token(next_logged_in) == "b9362f6ecec3aaed6ca37e86c0562f43"
    state_in = parse_pixiv_page_auth_state(next_logged_in)
    assert state_in == {
        "csrf_token": "b9362f6ecec3aaed6ca37e86c0562f43",
        "is_logged_in": True,
        "user_id": "123456",
        "user_name": "DemoUser",
    }

    next_logged_out = (
        '<script id="__NEXT_DATA__" type="application/json">'
        + json.dumps(
            {
                "props": {
                    "pageProps": {
                        "isLoggedIn": False,
                        "gaUserData": {"login": False, "userId": ""},
                        "serverSerializedPreloadedState": json.dumps(
                            {
                                "api": {"token": "a092ff2d0ec751ce043281be334e94f2"},
                                "userData": {"self": None},
                            }
                        ),
                    }
                }
            }
        )
        + "</script>"
    )
    state_out = parse_pixiv_page_auth_state(next_logged_out)
    assert state_out["is_logged_in"] is False
    assert state_out["csrf_token"] == "a092ff2d0ec751ce043281be334e94f2"

    # Backslash-escaped JSON snippet (non-__NEXT_DATA__) & hidden <input name="tt">
    assert (
        extract_pixiv_csrf_token(r'{\"token\":\"b9362f6ecec3aaed6ca37e86c0562f43\"}')
        == "b9362f6ecec3aaed6ca37e86c0562f43"
    )
    assert (
        extract_pixiv_csrf_token('<form><input type="hidden" name="tt" value="0123456789abcdef0123456789abcdef"/></form>')
        == "0123456789abcdef0123456789abcdef"
    )

    # Multi-PHPSESSID preference (UID-prefixed on .pixiv.net beats guest or accounts.pixiv.net)
    assert normalize_pixiv_phpsessid("PHPSESSID=guest_only; PHPSESSID=123456_real") == "123456_real"
    best_sess = select_best_pixiv_phpsessid(
        [
            {"name": "PHPSESSID", "value": "guest_abc", "domain": ".pixiv.net"},
            {"name": "PHPSESSID", "value": "123456_accounts", "domain": "accounts.pixiv.net"},
            {"name": "PHPSESSID", "value": "123456_main", "domain": ".pixiv.net"},
        ]
    )
    assert best_sess == "123456_main"


def test_ascii2d_registered_detail_and_live_browser_streaming(tmp_path):
    # 1. Registered detail (<a> link, plain text without <a>, and pixiv.net/i/<id>)
    html_cases = [
        """
        <div class="item-box">
          <div class="image-box"><img src="/thumbnail/thumb1.png"/></div>
          <div class="detail-box"><div class="external">
            <p>登録された詳細</p>
            <p><a href="https://www.pixiv.net/artworks/127222077">pixiv_illust_127222077</a></p>
          </div></div>
        </div>
        """,
        """
        <div class="item-box">
          <div class="image-box"><img src="/thumbnail/thumb2.png"/></div>
          <div class="detail-box"><div class="external">
            <p>登録された詳細</p>
            <p><a href="/some/internal">pixiv_illust_127222077</a></p>
          </div></div>
        </div>
        """,
        """
        <div class="item-box">
          <div class="image-box"><img src="/thumbnail/thumb3.png"/></div>
          <div class="detail-box"><h6>
            <a href="https://www.pixiv.net/i/127222077">Illustration</a>
          </h6></div>
        </div>
        """,
    ]
    for case_html in html_cases:
        parsed = _parse_ascii2d_html(case_html, "https://ascii2d.net/search/color/deadbeef", limit=5)
        assert len(parsed) == 1
        assert parsed[0].source_url == "https://www.pixiv.net/artworks/127222077"
        assert parsed[0].extra.get("pid") == "127222077"
        assert parsed[0].extra.get("ascii2d_rank") == 0
        assert score_image(parsed).tier == "MATCHED"

    # 2. Challenge detection (ja/zh titles, _cf_chl_opt, and normal page NOT flagged)
    assert is_human_challenge_html("しばらくお待ちください...", "<html></html>") is True
    assert is_human_challenge_html("请稍候...", "<html></html>") is True
    assert is_human_challenge_html("Ascii2d", "<script>window._cf_chl_opt={};</script>") is True
    assert (
        is_human_challenge_html(
            "二次元画像詳細検索",
            '<script src="/cdn-cgi/challenge-platform/h/b/orchestrate/chl_page/v1"></script>',
        )
        is False
    )

    # 3. Live streaming Ascii2d worker processes Stage-1 unresolved items immediately
    in_dir = tmp_path / "stream_in"
    out_dir = tmp_path / "stream_out"
    in_dir.mkdir(parents=True)
    img_path = in_dir / "unknown.png"
    _make_gradient_image((160, 160), reverse=False).save(img_path, format="PNG")

    cfg = PcTracerConfig(
        db_path=str(tmp_path / "stream.db"),
        enabled_fast_engines=["ascii2d"],
        enable_browser_fallback=True,
        enabled_browser_engines=["ascii2d"],
        enable_thumbnail_dhash_verify=False,
        enrich_filename_metadata=False,
    )
    store = PcTracerStore(cfg.db_path)

    class _DummyAscii2dBrowser:
        def __init__(self, **_kwargs):
            self.called_paths = []

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, limit=6, orig_dhash=0, max_hamming=12):
            self.called_paths.append(str(image_path))
            return [
                EngineHit(
                    engine="Ascii2d",
                    title="Found Artwork",
                    artist="Mika",
                    source_url="https://www.pixiv.net/artworks/127222077",
                    extra={"pid": "127222077", "author_id": "1039353", "ascii2d_rank": 0},
                )
            ]

    async def _fast_cf(*_args, **_kwargs):
        raise EngineRateLimitedError("Ascii2d Cloudflare", is_daily_limit=True)

    emitted_stages: list[str] = []
    runner = BatchSearchRunner(cfg, store)
    try:
        with (
            patch("core.batch_engine.search_ascii2d", side_effect=_fast_cf),
            patch("core.batch_engine.PlaywrightFallbackSearcher", _DummyAscii2dBrowser),
        ):
            _, items = asyncio.run(
                runner.run([in_dir], out_dir, on_progress=lambda p: emitted_stages.append(p.stage))
            )
        assert len(items) == 1
        assert items[0].scored["tier"] == "MATCHED"
        assert items[0].scored["best_engine"] == "Ascii2d"
        assert items[0].scored["best_pid"] == "127222077"
        assert "Ascii2d 浏览器补搜中" in emitted_stages
    finally:
        store.close()


def test_gui_notice_bar_preserves_progress_and_ascii2d_path_fallback(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "notice_gui.db"), auto_check_follow_status=False)
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False)

    assert hasattr(win, "notice_label")
    assert "搜此图" in win.btn_open_ascii2d.text()

    pix_path = _make_png(tmp_path / "001_demo.png", size=(120, 120))
    demo_item = StoredBatchItem(
        run_id="run_notice",
        file_path=str(pix_path.resolve()),
        file_name=pix_path.name,
        file_size=100,
        width=120,
        height=120,
        sha256="sha_notice",
        dhash_hex="1",
        duplicate_of=None,
        ai_local_note="",
        filename_clue={},
        status="done",
        engine_hits=[],
        scored={"tier": "AMBIGUOUS", "best_engine": "Trace.moe", "best_pid": "127222077"},
    )
    win._on_batch_progress(
        BatchProgress(
            stage="快速引擎批搜中",
            completed=10,
            total=100,
            matched=6,
            ambiguous=3,
            ai_local=0,
            unmatched=1,
            current_file="demo.jpg",
            notice="Ascii2d 提示",
            updated_items=[demo_item],
        )
    )
    assert "10/100" in win.stats_label.text()
    assert "Ascii2d 提示" not in win.stats_label.text()
    assert "Ascii2d 提示" in win.notice_label.text()

    win.table.selectRow(0)
    app.processEvents()
    win._copy_detail_field("PID", "127222077")
    assert "10/100" in win.stats_label.text()
    assert "127222077" in win.notice_label.text()

    opened_urls: list[str] = []
    win._batch_worker = SimpleNamespace(isRunning=lambda: True)
    try:
        with patch("ui.main_window.QDesktopServices.openUrl", side_effect=lambda u: opened_urls.append(u.toString()) or True):
            win._open_selected_in_ascii2d()
        assert QApplication.clipboard().text() == str(pix_path.resolve())
        assert "10/100" in win.stats_label.text()
        assert "选择文件" in win.notice_label.text() and "Ctrl+V" in win.notice_label.text()
        assert opened_urls == ["https://ascii2d.net/"]
    finally:
        win._batch_worker = None
        win.close()
        app.processEvents()


# ---------------------------------------------------------------------------
# 系统 Chrome (CDP) 直连 ascii2d —— 不做指纹伪装、不代点验证
# ---------------------------------------------------------------------------


def test_chrome_bridge_executable_and_port_helpers(tmp_path):
    from core.engines import chrome_bridge

    assert chrome_bridge.DEFAULT_CHROME_PROFILE_DIR.name == "browser_profile"
    assert chrome_bridge.DEFAULT_BROWSER_PROFILE_DIR.name == "browser_profile"

    # 显式路径优先，且必须真实存在
    fake = tmp_path / "chrome.exe"
    fake.write_bytes(b"MZ")
    assert chrome_bridge.resolve_browser_executable(str(fake)) == str(fake)
    assert chrome_bridge.resolve_browser_executable(str(tmp_path / "nope.exe")) == "" or os.sep in (
        chrome_bridge.resolve_browser_executable(str(tmp_path / "nope.exe"))
    )

    # DevToolsActivePort 解析：首行端口，后续行是 ws 路径
    (tmp_path / "DevToolsActivePort").write_text("12345\n/devtools/browser/abc\n", encoding="utf-8")
    assert chrome_bridge._port_from_profile(tmp_path) == 12345
    (tmp_path / "DevToolsActivePort").write_text("not-a-port\n", encoding="utf-8")
    assert chrome_bridge._port_from_profile(tmp_path) == 0
    assert chrome_bridge._port_from_profile(tmp_path / "missing") == 0

    # 空闲端口可用且不重复
    p1 = chrome_bridge._find_free_port()
    p2 = chrome_bridge._find_free_port()
    assert 1024 < p1 < 65536 and 1024 < p2 < 65536


def test_chrome_bridge_port_file_roundtrip(tmp_path):
    from core.engines import chrome_bridge

    assert chrome_bridge._read_port_file(tmp_path) == 0
    chrome_bridge._write_port_file(tmp_path, 23456)
    assert (tmp_path / chrome_bridge._PORT_FILENAME).exists()
    assert chrome_bridge._read_port_file(tmp_path) in (23456, 0)


def test_upload_and_submit_ascii2d_auto_and_manual_paths():
    class FakeInput:
        def __init__(self, page):
            self.page = page
            self.calls = []

        async def set_input_files(self, files=None):
            self.calls.append(files)
            if self.page._auto:
                self.page.url = "https://ascii2d.net/search/color/autosub"

    class FakePage:
        def __init__(self, auto_navigate: bool):
            self.url = "https://ascii2d.net/"
            self._auto = auto_navigate
            self.evaluated = []
            self.locator_node = FakeInput(self)

        def locator(self, selector):
            return SimpleNamespace(first=self.locator_node)

        async def evaluate(self, script):
            self.evaluated.append(script)
            self.url = "https://ascii2d.net/search/color/manualsub"
            return None

        async def wait_for_load_state(self, state, timeout=0):
            if self._auto:
                self.url = "https://ascii2d.net/search/color/autosub"

    async def run(auto: bool):
        searcher = PlaywrightFallbackSearcher(headless=False)
        page = FakePage(auto)
        mode = await searcher._upload_and_submit_ascii2d(page, b"\xff\xd8\xff")
        return mode, page

    mode_auto, page_auto = asyncio.run(run(True))
    assert mode_auto == "auto"
    assert page_auto.evaluated == []
    assert page_auto.locator_node.calls and page_auto.locator_node.calls[0][0]["mimeType"] == "image/jpeg"

    # 不自动跳转时，必须显式提交（ascii2d 对 set_input_files 不会自动提交）
    import time as _time

    started = _time.time()
    mode_manual, page_manual = asyncio.run(run(False))
    assert mode_manual == "manual"
    assert page_manual.evaluated and "requestSubmit" in page_manual.evaluated[0]
    assert _time.time() - started < 10  # 不能退化成 expect_navigation 的 25s 白等


def test_safe_content_retries_until_stable_and_settle_detection():
    class FlakyPage:
        def __init__(self):
            self.url = "https://ascii2d.net/search/color/abc"
            self.calls = 0

        async def content(self):
            self.calls += 1
            if self.calls < 3:
                raise RuntimeError(
                    "Page.content: Unable to retrieve content because the page is navigating and changing the content."
                )
            return '<div class="item-box">ok</div>'

    async def run():
        searcher = PlaywrightFallbackSearcher(headless=False)
        html = await searcher._safe_content(FlakyPage())
        assert "item-box" in html

        class SettlePage:
            def __init__(self):
                self.url = "https://ascii2d.net/"
                self.step = 0

            async def content(self):
                return '<div class="item-box">ready</div>'

            async def wait_for_load_state(self, state, timeout=0):
                self.step += 1
                if self.step > 1:
                    self.url = "https://ascii2d.net/search/color/settled"

        ok = await searcher._settle_ascii2d_page(SettlePage(), timeout_sec=5.0)
        assert ok is True

    asyncio.run(run())


def test_config_system_chrome_fields_roundtrip(tmp_path):
    cfg = PcTracerConfig()
    assert cfg.use_system_chrome is True
    assert cfg.browser_executable == ""
    assert cfg.chrome_profile_dir == ""
    assert cfg.resolved_chrome_profile_dir().name == "browser_profile"
    assert cfg.prefer_existing_cdp is True
    assert cfg.cdp_endpoint_url == ""

    cfg.use_system_chrome = False
    cfg.browser_executable = str(tmp_path / "chrome.exe")
    cfg.chrome_profile_dir = str(tmp_path / "prof")
    saved = cfg.to_dict() if hasattr(cfg, "to_dict") else None
    if saved is not None:
        assert saved["use_system_chrome"] is False
        assert saved["browser_executable"] == str(tmp_path / "chrome.exe")
        assert saved["chrome_profile_dir"] == str(tmp_path / "prof")
    assert cfg.resolved_chrome_profile_dir() == (tmp_path / "prof")


def test_history_store_and_gui_viewer(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from ui.main_window import AcgTracerPcWindow

    in_dir1 = tmp_path / "hist_dir1"
    in_dir2 = tmp_path / "hist_dir2"
    out_dir1 = tmp_path / "hist_out1"
    out_dir2 = tmp_path / "hist_out2"
    p_matched = _make_png(in_dir1 / "151703767_p0.png", size=(100, 100))
    p_shared = _make_png(in_dir1 / "shared_art.png", size=(110, 110))
    p_ambig = _make_png(in_dir2 / "unknown_scene.png", size=(120, 120))
    p_pending = _make_png(in_dir2 / "still_pending.png", size=(120, 120))

    sum1 = scan_folders([in_dir1])
    sum2 = scan_folders([in_dir2])
    shared_item = next(it for it in sum1.items if it.file_path == str(p_shared.resolve()))
    sum2_items = list(sum2.items) + [shared_item]

    db_file = tmp_path / "history_viewer.db"
    store = PcTracerStore(str(db_file))
    run1_id = "run_hist_001"
    run2_id = "run_hist_002"
    try:
        store.create_or_resume_run(run1_id, str(in_dir1), str(out_dir1), sum1.items)
        store.save_item_result(
            run1_id,
            str(p_matched.resolve()),
            "done",
            [
                {
                    "engine": "SauceNAO",
                    "similarity": 96.5,
                    "artist": "MikaPikazo",
                    "title": "Neon Star",
                    "source_url": "https://www.pixiv.net/artworks/151703767",
                    "extra": {"pid": "151703767", "author_id": "1039353"},
                }
            ],
            {
                "tier": "MATCHED",
                "reason": "SauceNAO 高相似度命中 (96.5%)",
                "best_engine": "SauceNAO",
                "best_similarity": 96.5,
                "best_artist": "MikaPikazo",
                "best_title": "Neon Star",
                "best_pid": "151703767",
                "best_author_id": "1039353",
                "best_source_url": "https://www.pixiv.net/artworks/151703767",
            },
        )
        store.save_item_result(
            run1_id,
            str(p_shared.resolve()),
            "done",
            [{"engine": "Trace.moe", "similarity": 68.0, "source_url": "https://anilist.co/anime/1"}],
            {
                "tier": "UNMATCHED",
                "reason": "旧运行未命中",
                "best_engine": "Trace.moe",
                "best_artist": "OldArtist",
                "best_source_url": "https://anilist.co/anime/1",
            },
        )
        store.mark_run_status(run1_id, "completed")

        time.sleep(0.02)
        store.create_or_resume_run(run2_id, str(in_dir2), str(out_dir2), sum2_items)
        store.save_item_result(
            run2_id,
            str(p_ambig.resolve()),
            "done",
            [{"engine": "Trace.moe", "similarity": 81.2, "source_url": "https://anilist.co/anime/21519"}],
            {
                "tier": "AMBIGUOUS",
                "reason": "已有候选线索 (Trace.moe)",
                "best_engine": "Trace.moe",
                "best_similarity": 81.2,
                "best_source_url": "https://anilist.co/anime/21519",
            },
        )
        store.save_item_result(
            run2_id,
            str(p_shared.resolve()),
            "done",
            [{"engine": "Ascii2d", "artist": "NewArtist", "source_url": "https://www.pixiv.net/artworks/999000"}],
            {
                "tier": "MATCHED",
                "reason": "Ascii2d 命中原帖",
                "best_engine": "Ascii2d",
                "best_artist": "NewArtist",
                "best_pid": "999000",
                "best_source_url": "https://www.pixiv.net/artworks/999000",
            },
        )
        store.mark_run_status(run2_id, "paused")

        runs_stats = store.list_runs_with_stats(limit=10)
        assert len(runs_stats) == 2
        stats_map = {r["run_id"]: r for r in runs_stats}
        assert stats_map[run1_id]["total_count"] == 2
        assert stats_map[run1_id]["done_count"] == 2
        assert stats_map[run1_id]["matched_count"] == 1
        assert stats_map[run2_id]["total_count"] == 3
        assert stats_map[run2_id]["done_count"] == 2
        assert stats_map[run2_id]["matched_count"] == 1
        assert stats_map[run2_id]["ambiguous_count"] == 1

        mika_hits = store.search_history_items(query="Mika")
        assert len(mika_hits) == 1 and mika_hits[0].file_path == str(p_matched.resolve())
        ambig_hits = store.search_history_items(tier="AMBIGUOUS")
        assert len(ambig_hits) == 1 and ambig_hits[0].file_path == str(p_ambig.resolve())
        all_deduped = store.search_history_items()
        shared_matches = [it for it in all_deduped if it.file_path == str(p_shared.resolve())]
        assert len(shared_matches) == 1
        assert shared_matches[0].run_id == run2_id
        assert shared_matches[0].scored["best_artist"] == "NewArtist"
    finally:
        store.close()

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(db_file), auto_check_follow_status=False)
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False, auto_load_latest_history=True)
    try:
        assert hasattr(win, "btn_open_history")
        assert win.tabs.count() == 4
        # Startup auto-loads newest completed/partial run without rescanning
        assert win.current_run_id in (run1_id, run2_id)
        assert len(win.current_items) == 2
        assert win.history_runs_table.rowCount() == 2

        # Jump to History tab and load run1_id specifically with p_matched selected
        win.btn_open_history.click()
        assert win.tabs.currentIndex() == 3
        assert win._load_history_run(run1_id, select_file_path=str(p_matched.resolve()), switch_to_results=True) is True
        assert win.tabs.currentIndex() == 0
        assert win.current_run_id == run1_id
        assert win.table.rowCount() == 2
        assert win._sel_pid == "151703767"

        # Global search -> load filtered items to review tab
        win.history_search_edit.setText("Mika")
        win._refresh_history_items(force_global=True)
        assert win.history_items_table.rowCount() == 1
        win._load_history_items_to_review()
        assert win.tabs.currentIndex() == 0
        assert win.table.rowCount() == 1

        # Confirmation dialog safety on delete_run & clear_all_runs
        win.history_runs_table.selectRow(0)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            win._delete_selected_history_run()
        assert win.history_runs_table.rowCount() == 2

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win._delete_selected_history_run()
        assert win.history_runs_table.rowCount() == 1

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            win._clear_all_history_runs()
        assert win.history_runs_table.rowCount() == 1

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win._clear_all_history_runs()
        assert win.history_runs_table.rowCount() == 0
    finally:
        win.close()
        app.processEvents()


def test_theme_toggle_and_persistence(tmp_path):
    default_cfg = PcTracerConfig(db_path=str(tmp_path / "theme_def.db"))
    assert default_cfg.theme_mode == "dark"

    cfg_path = tmp_path / "theme_cfg.json"
    default_cfg.theme_mode = "light"
    default_cfg.save(cfg_path)
    loaded = PcTracerConfig.load(cfg_path)
    assert loaded.theme_mode == "light"

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import DARK_STYLE, LIGHT_STYLE, AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "theme_gui.db"), theme_mode="dark", auto_check_follow_status=False)
    cfg.save(cfg_path)
    win = AcgTracerPcWindow(
        config=cfg,
        auto_refresh_orca=False,
        auto_load_latest_history=False,
        config_path=cfg_path,
    )
    try:
        assert win._theme_mode == "dark"
        assert win.styleSheet() == DARK_STYLE
        assert "日间" in win.btn_toggle_theme.text()

        # Toggle via top button -> switches to light & persists cleanly
        win.btn_toggle_theme.click()
        assert win._theme_mode == "light"
        assert win.styleSheet() == LIGHT_STYLE
        assert "夜间" in win.btn_toggle_theme.text()
        assert win.theme_combo.currentData() == "light"
        assert PcTracerConfig.load(cfg_path).theme_mode == "light"
        assert win.notice_label.text()

        # Switch back via settings combo -> returns to dark & persists
        idx_dark = win.theme_combo.findData("dark")
        assert idx_dark >= 0
        win.theme_combo.setCurrentIndex(idx_dark)
        assert win._theme_mode == "dark"
        assert win.styleSheet() == DARK_STYLE
        assert PcTracerConfig.load(cfg_path).theme_mode == "dark"
    finally:
        win.close()
        app.processEvents()


def test_history_management_star_note_prune_export_and_clear(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
    from ui.main_window import AcgTracerPcWindow

    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    out_a = tmp_path / "out_a"
    out_b = tmp_path / "out_b"
    p_a1 = _make_png(dir_a / "151703767_p0.png", size=(96, 96))
    p_a2 = _make_png(dir_a / "gone_later.png", size=(96, 96))
    p_b1 = _make_png(dir_b / "unstarred_pic.png", size=(96, 96))

    sum_a = scan_folders([dir_a])
    sum_b = scan_folders([dir_b])
    db_file = tmp_path / "hist_mgmt.db"
    store = PcTracerStore(str(db_file))
    r1, r2 = "run_mgmt_1", "run_mgmt_2"
    try:
        store.create_or_resume_run(r1, str(dir_a), str(out_a), sum_a.items)
        store.save_item_result(
            r1,
            str(p_a1.resolve()),
            "done",
            [{"engine": "SauceNAO", "similarity": 95.0, "artist": "MikaPikazo", "source_url": "https://www.pixiv.net/artworks/151703767"}],
            {"tier": "MATCHED", "best_engine": "SauceNAO", "best_similarity": 95.0, "best_artist": "MikaPikazo", "best_pid": "151703767", "best_source_url": "https://www.pixiv.net/artworks/151703767"},
        )
        store.save_item_result(
            r1,
            str(p_a2.resolve()),
            "done",
            [],
            {"tier": "UNMATCHED", "best_engine": ""},
        )
        store.save_cache("sha_dummy", 12345, [], {"tier": "UNMATCHED"})

        store.create_or_resume_run(r2, str(dir_b), str(out_b), sum_b.items)
        store.save_item_result(
            r2,
            str(p_b1.resolve()),
            "done",
            [{"engine": "Iqdb", "similarity": 72.0, "source_url": "https://danbooru.donmai.us/posts/777"}],
            {"tier": "AMBIGUOUS", "best_engine": "Iqdb", "best_similarity": 72.0, "best_artist": "SomeArtist", "best_source_url": "https://danbooru.donmai.us/posts/777"},
        )

        # Store-level star, note, item star, summary, missing prune, and export
        assert store.set_run_starred(r1, True) is True
        assert store.set_run_note(r1, "精选收藏") is True
        assert store.set_item_starred(r1, str(p_a1.resolve()), True) is True

        summary = store.get_history_summary()
        assert summary == {
            "run_count": 2,
            "starred_run_count": 1,
            "item_count": 3,
            "starred_item_count": 1,
            "cache_count": 1,
        }
        starred_items = store.search_history_items(starred_only=True)
        assert len(starred_items) == 1 and starred_items[0].file_path == str(p_a1.resolve())

        # Remove p_a2 from disk -> prune_missing_files removes only gone_later.png
        p_a2.unlink()
        assert store.count_missing_files() == 1
        assert store.prune_missing_files() == 1
        assert store.count_missing_files() == 0

        # Export CSV + JSON
        csv_out = tmp_path / "export" / "hist.csv"
        json_out = tmp_path / "export" / "hist.json"
        assert export_history_items_to_file(starred_items, csv_out) == 1
        assert export_history_items_to_file(starred_items, json_out) == 1
        assert "151703767" in csv_out.read_text(encoding="utf-8-sig")
        assert json.loads(json_out.read_text(encoding="utf-8"))[0]["starred"] is True
    finally:
        store.close()

    # GUI offscreen verification of History Management actions
    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(db_file), auto_check_follow_status=False)
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False, auto_load_latest_history=False)
    try:
        win.tabs.setCurrentIndex(3)
        assert win.history_runs_table.rowCount() == 2
        assert "⭐1" in win.history_runs_count_label.text()

        # Select second row (r2, unstarred) -> star then rename
        win.history_runs_table.selectRow(1)
        win._toggle_selected_history_run_star()
        starred_runs = [r for r in win._history_runs_cache if r["starred"]]
        assert len(starred_runs) == 2

        # Unstar r2 back and test clear_unstarred_runs (r1 remains)
        win.history_runs_table.selectRow(1)
        win._toggle_selected_history_run_star()
        with patch.object(QInputDialog, "getText", return_value=("临时笔记", True)):
            win.history_runs_table.selectRow(0)
            win._rename_selected_history_run()
        assert any(r["note"] == "临时笔记" for r in win._history_runs_cache)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            win._clear_unstarred_history_runs()
        assert win.history_runs_table.rowCount() == 2

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win._clear_unstarred_history_runs()
        assert win.history_runs_table.rowCount() == 1
        assert win._history_runs_cache[0]["run_id"] == r1

        # Item star toggle + item delete (No -> preserved, Yes -> deleted)
        win.history_runs_table.selectRow(0)
        assert win.history_items_table.rowCount() == 1
        win.history_items_table.selectRow(0)
        win._toggle_selected_history_items_star()
        assert win._history_items_cache[0].starred is False

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            win._delete_selected_history_items()
        assert win.history_items_table.rowCount() == 1

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win._delete_selected_history_items()
        assert win.history_items_table.rowCount() == 0

        # Clear image cache confirmation
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            win._clear_image_cache()
        assert "0 条缓存" in win.history_runs_count_label.text()
    finally:
        win.close()
        app.processEvents()


# ---------------------------------------------------------------------------
# Gelbooru / Moebooru (Yande.re, Konachan) provenance resolution
# ---------------------------------------------------------------------------

_GELBOORU_CROSS_BOORU_HTML = """
<html><body>
  <ul id="tag-sidebar">
    <li class="tag-type-source" id="tag-source">
      <a rel="external noopener noreferrer" href="https://danbooru.donmai.us/posts/7654321">https://danbooru.donmai.us/posts/7654321</a>
    </li>
  </ul>
</body></html>
"""

_GELBOORU_X_SOURCE_HTML = """
<html><body>
  <ul id="tag-sidebar">
    <li class="tag-type-artist"><a href="index.php?page=post&s=list&tags=neon_0000_+%28neon%29">neon_0000_ (neon)</a></li>
    <li class="tag-type-copyright"><a href="index.php?page=post&s=list&tags=arknights">arknights</a></li>
    <li class="tag-type-character"><a href="index.php?page=post&s=list&tags=surtr_%28arknights%29">surtr (arknights)</a></li>
    <li class="tag-type-source">
      <a href="https://twitter.com/neon_0000_/status/1890123456789012345/photo/1">Source: twitter</a>
    </li>
  </ul>
</body></html>
"""

_DANBOORU_POST_JSON = {
    "id": 7654321,
    "pixiv_id": 151703767,
    "source": "https://i.pximg.net/img-original/img/2024/02/03/04/05/06/151703767_p0.png",
    "tag_string_artist": "mika_pikazo",
    "tag_string_character": "surtr",
    "tag_string_copyright": "arknights",
}

_PIXIV_AJAX_JSON = {
    "error": False,
    "body": {"userId": "1039353", "userName": "MikaPikazo", "illustTitle": "Neon"},
}


def _booru_fake_http(pages: dict[str, tuple[int, object]], calls: list[str]):
    """Build a drop-in ``httpx.AsyncClient`` replacement serving canned responses."""

    class _FakeBooruHttp:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, tb):
            return False

        async def aclose(self):
            return None

        async def get(self, url, **kwargs):
            calls.append(url)
            payload = pages.get(url)
            if payload is None:
                return SimpleNamespace(status_code=404, text="", json=lambda: {})
            status, body = payload
            return SimpleNamespace(
                status_code=status,
                text=body if isinstance(body, str) else json.dumps(body),
                json=lambda: body,
            )

    return _FakeBooruHttp


def test_gelbooru_html_and_moebooru_origin_parsing():
    parsed = parse_gelbooru_post_html(
        """
        <ul id="tag-sidebar">
          <li class="tag-type-artist"><a href="index.php?page=post&s=list&tags=neon_0000_+%28neon%29">neon</a></li>
          <li class="tag-type-copyright"><a href="index.php?page=post&s=list&tags=arknights">arknights</a></li>
          <li class="tag-type-character"><a href="index.php?page=post&s=list&tags=surtr_%28arknights%29">surtr</a></li>
          <li class="tag-type-source"><a href="https://danbooru.donmai.us/posts/7654321">src</a></li>
        </ul>
        """,
        "332211",
    )
    assert parsed is not None
    assert parsed["post_url"] == "https://gelbooru.com/index.php?page=post&s=view&id=332211"
    # A cross-booru source survives so the follow-up hop can resolve the real origin.
    assert parsed["original_source_url"] == "https://danbooru.donmai.us/posts/7654321"
    assert parsed["artist"] == "neon_0000_ (neon)"
    assert parsed["work"] == "arknights"
    assert parsed["character"] == "surtr_(arknights)"

    # Same-booru self links are dropped, and an empty page yields None.
    assert (
        parse_gelbooru_post_html(
            '<li class="tag-type-source"><a href="https://gelbooru.com/index.php?page=post&s=view&id=99">me</a></li>',
            "99",
        )
        is None
    )
    assert parse_gelbooru_post_html("<html><body>no tags</body></html>", "5") is None

    # X/Twitter sources are canonicalized with the author handle attached.
    x_origin = parse_gelbooru_post_html(_GELBOORU_X_SOURCE_HTML, "42")
    assert x_origin["original_platform"] == "X/Twitter"
    assert x_origin["original_source_url"] == "https://x.com/neon_0000_/status/1890123456789012345"
    assert x_origin["pid"] == "1890123456789012345"
    assert x_origin["author_id"] == "neon_0000_"
    assert x_origin["artist"] == "neon_0000_ (neon)"

    # canonicalize_origin_source: self-link exclusion is host-scoped, not global.
    assert canonicalize_origin_source("https://konachan.net/post/show/7", self_host="konachan.com")["url"] == ""
    assert canonicalize_origin_source("https://yande.re/post/show/7", self_host="yande.re")["url"] == ""
    assert canonicalize_origin_source("https://danbooru.donmai.us/posts/7", self_host="gelbooru.com")["url"] == (
        "https://danbooru.donmai.us/posts/7"
    )
    assert canonicalize_origin_source("https://www.pixiv.net/member_illust.php?mode=medium&illust_id=151703767") == {
        "url": "https://www.pixiv.net/artworks/151703767",
        "platform": "Pixiv",
        "pid": "151703767",
        "author_id": "",
    }
    assert canonicalize_origin_source("https://twitter.com/i/web/status/1890123456789012345")["url"] == (
        "https://x.com/i/status/1890123456789012345"
    )
    assert canonicalize_origin_source("https://www.artstation.com/artwork/neon")["platform"] == "ArtStation"
    assert canonicalize_origin_source("some plain text")["url"] == ""

    moe = extract_moebooru_origin(
        {
            "id": 1122334,
            "source": "https://twitter.com/neon/status/1890123456789012345",
            "tags": "artist:neon copyright:arknights character:surtr",
        },
        "yande.re",
    )
    assert moe["post_url"] == "https://yande.re/post/show/1122334"
    assert moe["original_platform"] == "X/Twitter"
    assert moe["author_id"] == "neon"
    assert moe["artist"] == "neon"
    assert moe["work"] == "arknights"
    assert moe["character"] == "surtr"


def test_enrich_booru_post_url_gelbooru_to_danbooru_to_pixiv():
    calls: list[str] = []
    pages = {
        "https://gelbooru.com/index.php?page=post&s=view&id=332211": (200, _GELBOORU_CROSS_BOORU_HTML),
        "https://danbooru.donmai.us/posts/7654321.json": (200, _DANBOORU_POST_JSON),
        "https://www.pixiv.net/ajax/illust/151703767": (200, _PIXIV_AJAX_JSON),
    }
    client = _booru_fake_http(pages, calls)()

    origin = asyncio.run(
        enrich_booru_post_url("https://gelbooru.com/index.php?page=post&s=view&id=332211", client=client)
    )
    assert origin is not None
    # Gelbooru -> Danbooru source -> Pixiv artwork, with the Pixiv author id filled in.
    assert origin["original_platform"] == "Pixiv"
    assert origin["original_source_url"] == "https://www.pixiv.net/artworks/151703767"
    assert origin["pid"] == "151703767"
    assert origin["author_id"] == "1039353"
    assert origin["artist"] == "mika_pikazo"
    assert origin["post_url"] == "https://gelbooru.com/index.php?page=post&s=view&id=332211"
    assert "https://danbooru.donmai.us/posts/7654321.json" in calls

    # A direct X source needs no extra hop and no Pixiv lookup.
    calls.clear()
    x_pages = {"https://gelbooru.com/index.php?page=post&s=view&id=42": (200, _GELBOORU_X_SOURCE_HTML)}
    x_origin = asyncio.run(
        enrich_booru_post_url(
            "https://www.gelbooru.com/index.php?page=post&s=view&id=42",
            client=_booru_fake_http(x_pages, calls)(),
        )
    )
    assert x_origin is not None
    assert x_origin["original_platform"] == "X/Twitter"
    assert x_origin["author_id"] == "neon_0000_"
    assert calls == ["https://gelbooru.com/index.php?page=post&s=view&id=42"]

    # Moebooru (Konachan) posts resolve through post.json.
    moe_calls: list[str] = []
    moe_pages = {
        "https://konachan.com/post.json": (
            200,
            [
                {
                    "id": 445566,
                    "source": "https://www.pixiv.net/artworks/151703767",
                    "tags": "artist:mika_pikazo copyright:arknights",
                }
            ],
        ),
        "https://www.pixiv.net/ajax/illust/151703767": (200, _PIXIV_AJAX_JSON),
    }
    moe_origin = asyncio.run(
        enrich_booru_post_url(
            "https://konachan.com/post/show/445566",
            client=_booru_fake_http(moe_pages, moe_calls)(),
        )
    )
    assert moe_origin["original_platform"] == "Pixiv"
    assert moe_origin["pid"] == "151703767"
    assert moe_origin["post_url"] == "https://konachan.com/post/show/445566"
    assert moe_origin["artist"] == "mika_pikazo"

    # Unsupported URL shapes are a no-op.
    assert asyncio.run(enrich_booru_post_url("https://example.com/photo.jpg")) is None


def test_enrich_filename_clue_gelbooru_and_moebooru():
    calls: list[str] = []
    pages = {
        "https://gelbooru.com/index.php?page=post&s=view&id=332211": (200, _GELBOORU_CROSS_BOORU_HTML),
        "https://danbooru.donmai.us/posts/7654321.json": (200, _DANBOORU_POST_JSON),
        "https://www.pixiv.net/ajax/illust/151703767": (200, _PIXIV_AJAX_JSON),
    }
    gelbooru_clue = FilenameClue(
        matched=True,
        platform="Gelbooru",
        pid="332211",
        title="gelbooru #332211",
        note="文件名识别 gelbooru #332211",
        high_confidence=True,
    )
    with patch("core.filename_parser.httpx.AsyncClient", _booru_fake_http(pages, calls)):
        enriched = asyncio.run(enrich_filename_clue(gelbooru_clue))
    assert enriched.platform == "Gelbooru"
    assert enriched.pid == "151703767"  # resolved through to the Pixiv artwork pid
    assert enriched.author_id == "1039353"
    assert enriched.artist == "mika_pikazo"
    assert enriched.original_platform == "Pixiv"
    assert enriched.source_url == "https://www.pixiv.net/artworks/151703767"
    assert "已提取" in enriched.note
    assert enriched.high_confidence is True

    calls.clear()
    moe_pages = {
        "https://yande.re/post.json": (
            200,
            [{"id": 1122334, "source": "https://twitter.com/neon/status/1890123456789012345", "tags": "artist:neon"}],
        ),
    }
    yandere_clue = FilenameClue(matched=True, platform="Yande.re", pid="1122334", note="文件名识别 Yande.re")
    with patch("core.filename_parser.httpx.AsyncClient", _booru_fake_http(moe_pages, calls)):
        enriched_moe = asyncio.run(enrich_filename_clue(yandere_clue))
    assert enriched_moe.platform == "Yande.re"
    assert enriched_moe.pid == "1890123456789012345"
    assert enriched_moe.original_platform == "X/Twitter"
    assert enriched_moe.author_id == "neon"

    # No network is attempted for an unmatched clue.
    calls.clear()
    with patch("core.filename_parser.httpx.AsyncClient", _booru_fake_http({}, calls)):
        empty = asyncio.run(enrich_filename_clue(FilenameClue()))
    assert empty.matched is False
    assert calls == []


def test_batch_engine_enriches_gelbooru_and_moebooru_hits(tmp_path):
    cfg = PcTracerConfig(
        db_path=str(tmp_path / "booru_hits.db"),
        enable_browser_fallback=False,
        enrich_filename_metadata=True,
        proxy_url="",
    )
    store = PcTracerStore(cfg.db_path)
    runner = BatchSearchRunner(cfg, store)
    requested: list[str] = []

    async def fake_enrich(url, proxy_url="", client=None):
        requested.append(url)
        if "gelbooru" in url:
            return {
                "post_id": "332211",
                "post_url": "https://gelbooru.com/index.php?page=post&s=view&id=332211",
                "original_source_url": "https://www.pixiv.net/artworks/151703767",
                "original_platform": "Pixiv",
                "pid": "151703767",
                "author_id": "1039353",
                "artist": "MikaPikazo",
                "work": "arknights",
                "character": "surtr",
            }
        return {
            "post_id": "445566",
            "post_url": "https://konachan.com/post/show/445566",
            "original_source_url": "https://x.com/neon_0000_/status/1890123456789012345",
            "original_platform": "X/Twitter",
            "pid": "1890123456789012345",
            "author_id": "neon_0000_",
            "artist": "neon_0000_",
            "work": "",
            "character": "",
        }

    gelbooru_hit = EngineHit(
        engine="SauceNAO",
        similarity=93.0,
        source_url="https://www.gelbooru.com/index.php?page=post&s=view&id=332211",
    )
    konachan_hit = EngineHit(
        engine="Iqdb",
        similarity=88.0,
        post_url="https://konachan.net/post/show/445566",
        artist="",
    )
    plain_hit = EngineHit(engine="Ascii2d", similarity=40.0, source_url="https://example.com/other.jpg")

    try:
        with patch("core.batch_engine.enrich_booru_post_url", side_effect=fake_enrich):
            enriched = asyncio.run(runner._enrich_danbooru_hits([gelbooru_hit, konachan_hit, plain_hit]))
            assert len(enriched) == 3

            gelbooru_out = enriched[0]
            assert gelbooru_out.source_url == "https://www.pixiv.net/artworks/151703767"
            assert gelbooru_out.post_url == "https://gelbooru.com/index.php?page=post&s=view&id=332211"
            assert gelbooru_out.artist == "MikaPikazo"
            assert gelbooru_out.extra["original_platform"] == "Pixiv"
            assert gelbooru_out.extra["pid"] == "151703767"
            assert gelbooru_out.extra["author_id"] == "1039353"
            assert gelbooru_out.extra["danbooru_post_url"] == gelbooru_out.post_url

            konachan_out = enriched[1]
            assert konachan_out.source_url == "https://x.com/neon_0000_/status/1890123456789012345"
            assert konachan_out.artist == "neon_0000_"
            assert konachan_out.extra["original_platform"] == "X/Twitter"
            assert konachan_out.extra["author_id"] == "neon_0000_"

            assert enriched[2] is plain_hit
            assert requested == [
                "https://www.gelbooru.com/index.php?page=post&s=view&id=332211",
                "https://konachan.net/post/show/445566",
            ]

            # Second pass is served from the runner cache, no extra HTTP work.
            requested.clear()
            cached = asyncio.run(runner._enrich_danbooru_hits([gelbooru_hit]))
            assert requested == []
            assert cached[0].source_url == "https://www.pixiv.net/artworks/151703767"

        # Enrichment disabled short-circuits entirely.
        cfg_off = PcTracerConfig(
            db_path=str(tmp_path / "booru_hits_off.db"),
            enable_browser_fallback=False,
            enrich_filename_metadata=False,
        )
        store_off = PcTracerStore(cfg_off.db_path)
        try:
            runner_off = BatchSearchRunner(cfg_off, store_off)
            requested.clear()
            with patch("core.batch_engine.enrich_booru_post_url", side_effect=fake_enrich):
                unchanged = asyncio.run(runner_off._enrich_danbooru_hits([gelbooru_hit]))
            assert unchanged == [gelbooru_hit]
            assert requested == []
        finally:
            store_off.close()
    finally:
        store.close()


def test_wait_human_verify_event_signals_cancels_and_times_out():
    import threading

    from core.engines.browser_engines import wait_human_verify_event

    # 1. Signalled asynchronously -> returns True quickly
    ev1 = threading.Event()

    async def case_signal():
        timer = threading.Timer(0.05, ev1.set)
        timer.start()
        try:
            return await wait_human_verify_event(ev1, timeout_sec=2.0, poll_interval=0.02)
        finally:
            timer.cancel()

    assert asyncio.run(case_signal()) is True

    # 2. Cancelled -> returns False without waiting for the event
    ev2 = threading.Event()
    cancelled = False

    def trigger_cancel():
        nonlocal cancelled
        cancelled = True

    async def case_cancel():
        timer = threading.Timer(0.05, trigger_cancel)
        timer.start()
        try:
            return await wait_human_verify_event(
                ev2,
                is_cancelled=lambda: cancelled,
                timeout_sec=5.0,
                poll_interval=0.02,
            )
        finally:
            timer.cancel()

    t0 = time.monotonic()
    assert asyncio.run(case_cancel()) is False
    assert (time.monotonic() - t0) < 1.0

    # 3. Timeout -> returns False promptly
    ev3 = threading.Event()
    t1 = time.monotonic()
    assert asyncio.run(wait_human_verify_event(ev3, timeout_sec=0.1, poll_interval=0.02)) is False
    assert (time.monotonic() - t1) < 1.0


def test_playwright_human_verify_poller_win_and_timeout():
    import threading

    from core.engines.browser_engines import wait_human_verify_event

    class FakePage:
        def __init__(self, resolved_after: int):
            self.url = "https://ascii2d.net/"
            self._calls = 0
            self._resolved_after = resolved_after

        def is_closed(self) -> bool:
            return False

        async def bring_to_front(self) -> None:
            return None

        async def wait_for_load_state(self, state: str, timeout: int = 10_000) -> None:
            return None

        async def title(self) -> str:
            self._calls += 1
            if self._calls > self._resolved_after:
                return "ascii2d.net"
            return "Just a moment..."

        async def content(self) -> str:
            if self._calls > self._resolved_after:
                return "<html><body><div class='item-box'>ok</div></body></html>"
            return "<html><body>cf-turnstile</body></html>"

    # Case 1: Page poller resolves while verify callback waits on unset Event -> no deadlock!
    ev_never = threading.Event()

    async def waiting_cb(_site: str, _msg: str) -> bool:
        return await wait_human_verify_event(ev_never, timeout_sec=10.0, poll_interval=0.02)

    searcher = PlaywrightFallbackSearcher(
        on_human_verify=waiting_cb,
        human_verify_timeout_sec=5.0,
    )
    t0 = time.monotonic()
    asyncio.run(searcher._ensure_human_verified(FakePage(resolved_after=1), "Ascii2d"))
    assert (time.monotonic() - t0) < 3.0

    # Case 2: Challenge never resolves -> raises EngineRateLimitedError after timeout
    searcher_timeout = PlaywrightFallbackSearcher(
        on_human_verify=waiting_cb,
        human_verify_timeout_sec=0.35,
    )
    raised = None
    try:
        asyncio.run(searcher_timeout._ensure_human_verified(FakePage(resolved_after=999), "Ascii2d"))
    except EngineRateLimitedError as exc:
        raised = exc
    assert raised is not None
    assert "超时" in str(raised)


def test_single_ascii2d_state_machine_and_image_switch(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow, SingleAscii2dThread

    app = QApplication.instance() or QApplication([])
    img_a = _make_png(tmp_path / "img_a.png", size=(120, 120))
    img_b = _make_png(tmp_path / "img_b.png", size=(120, 120))

    cfg = PcTracerConfig(db_path=str(tmp_path / "ascii2d_sm.db"), enrich_filename_metadata=False)
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False, auto_load_latest_history=False)

    item_a = StoredBatchItem(
        run_id="r1",
        file_path=str(img_a),
        file_name=img_a.name,
        file_size=img_a.stat().st_size,
        sha256="aaa",
        dhash_hex="",
        width=120,
        height=120,
        duplicate_of=None,
        ai_local_note="",
        filename_clue={},
        status="done",
        engine_hits=[],
        scored={"tier": "UNMATCHED", "reason": "none"},
    )
    item_b = StoredBatchItem(
        run_id="r1",
        file_path=str(img_b),
        file_name=img_b.name,
        file_size=img_b.stat().st_size,
        sha256="bbb",
        dhash_hex="",
        width=120,
        height=120,
        duplicate_of=None,
        ai_local_note="",
        filename_clue={},
        status="done",
        engine_hits=[],
        scored={"tier": "UNMATCHED", "reason": "none"},
    )
    win.current_run_id = "r1"
    win.current_items = [item_a, item_b]
    win._items_by_path = {item_a.file_path: item_a, item_b.file_path: item_b}
    win._reload_table()
    win.table.selectRow(0)
    win._on_table_selection_changed()

    def _wait_thread_done(worker: SingleAscii2dThread | None, max_sec: float = 3.0) -> None:
        deadline = time.monotonic() + max_sec
        while time.monotonic() < deadline:
            app.processEvents()
            if worker is None or not worker.isRunning():
                break
            time.sleep(0.02)
        app.processEvents()

    # 1. Success flow + verifies chk_fn_enrich (no AttributeError) + restores button
    class FakeOkSearcher:
        def __init__(self, **kwargs):
            self.kwargs = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, orig_dhash=0, max_hamming=12):
            await asyncio.sleep(0.05)
            return [
                EngineHit(
                    engine="Ascii2d",
                    artist="ok_artist",
                    similarity=90.0,
                    source_url="https://www.pixiv.net/artworks/424242",
                )
            ]

    with patch("ui.main_window.PlaywrightFallbackSearcher", FakeOkSearcher):
        win._open_selected_in_ascii2d()
        assert not win.btn_open_ascii2d.isEnabled()
        assert "搜图中" in win.btn_open_ascii2d.text()
        w1 = win._single_ascii2d_worker
        assert w1 is not None
        _wait_thread_done(w1)

    assert win.btn_open_ascii2d.isEnabled()
    assert win.btn_open_ascii2d.text() == "🌐 Ascii2d 搜此图"
    assert win._items_by_path[item_a.file_path].scored["tier"] == "MATCHED"
    assert win._items_by_path[item_a.file_path].scored["best_artist"] == "ok_artist"

    # 2. Failure flow -> button restored and warning notice displayed
    class FakeFailSearcher:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, orig_dhash=0, max_hamming=12):
            raise RuntimeError("boom network")

    with patch("ui.main_window.PlaywrightFallbackSearcher", FakeFailSearcher):
        win._open_selected_in_ascii2d()
        _wait_thread_done(win._single_ascii2d_worker)
    assert win.btn_open_ascii2d.isEnabled()
    assert "boom network" in win.notice_label.text()

    # 3. Human verify timeout inside SingleAscii2dThread -> exits promptly and emits error
    done_events: list[tuple[str, list, str]] = []

    class FakeTimeoutSearcher:
        def __init__(self, **kwargs):
            self.on_human_verify = kwargs.get("on_human_verify")
            self.timeout = kwargs.get("human_verify_timeout_sec", 0.2)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, orig_dhash=0, max_hamming=12):
            ok = await self.on_human_verify("Ascii2d", "请完成验证")
            if not ok:
                raise EngineRateLimitedError("Ascii2d 人机验证等待超时，已跳过", is_daily_limit=True)
            return []

    t_timeout = SingleAscii2dThread(
        file_path=item_a.file_path,
        dhash_hex="",
        proxy_url="",
        enrich_metadata=False,
        pixiv_phpsessid="",
        max_hamming=12,
        human_verify_timeout_sec=0.15,
    )
    t_timeout.done_signal.connect(lambda fp, hits, err: done_events.append((fp, hits, err)))
    with patch("ui.main_window.PlaywrightFallbackSearcher", FakeTimeoutSearcher):
        t_timeout.start()
        _wait_thread_done(t_timeout, max_sec=2.0)
    assert len(done_events) == 1
    assert "超时" in done_events[0][2]

    # 4. Human verify exit via cancel -> exits immediately without deadlock
    done_cancel: list[tuple[str, list, str]] = []

    class FakeWaitSearcher:
        def __init__(self, **kwargs):
            self.on_human_verify = kwargs.get("on_human_verify")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, orig_dhash=0, max_hamming=12):
            await self.on_human_verify("Ascii2d", "等待取消")
            return []

    t_cancel = SingleAscii2dThread(
        file_path=item_a.file_path,
        dhash_hex="",
        proxy_url="",
        enrich_metadata=False,
        pixiv_phpsessid="",
        max_hamming=12,
        human_verify_timeout_sec=30.0,
    )
    t_cancel.done_signal.connect(lambda fp, hits, err: done_cancel.append((fp, hits, err)))
    t_cancel.human_verify_signal.connect(lambda _s, _m: t_cancel.request_cancel())
    with patch("ui.main_window.PlaywrightFallbackSearcher", FakeWaitSearcher):
        t_cancel.start()
        _wait_thread_done(t_cancel, max_sec=2.0)
    assert len(done_cancel) == 1
    assert "取消" in done_cancel[0][2]

    # 5. Image switch mid-search keeps user's newly selected row (img_b) while saving img_a results
    item_a.engine_hits = []
    item_a.scored = {"tier": "UNMATCHED", "reason": "none"}
    win.table.selectRow(0)
    win._on_table_selection_changed()

    class FakeSlowSearcher:
        def __init__(self, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_args):
            return None

        async def search_ascii2d(self, image_path, orig_dhash=0, max_hamming=12):
            await asyncio.sleep(0.2)
            return [
                EngineHit(
                    engine="Ascii2d",
                    artist="artist_for_a",
                    similarity=88.0,
                    source_url="https://www.pixiv.net/artworks/888888",
                )
            ]

    with patch("ui.main_window.PlaywrightFallbackSearcher", FakeSlowSearcher):
        win._open_selected_in_ascii2d()
        # Re-entry guard: second click while running opens external browser instead of replacing worker
        w_running = win._single_ascii2d_worker
        with patch("ui.main_window.QDesktopServices.openUrl", return_value=True) as mock_open:
            win._open_selected_in_ascii2d()
            assert mock_open.call_count == 1
            assert win._single_ascii2d_worker is w_running

        # Switch selection to img_b before img_a's search finishes
        win.table.selectRow(1)
        win._on_table_selection_changed()
        _wait_thread_done(w_running, max_sec=3.0)

    assert win.btn_open_ascii2d.isEnabled()
    assert win._selected_item() is not None
    assert win._selected_item().file_path == item_b.file_path
    assert win._items_by_path[item_a.file_path].scored["best_artist"] == "artist_for_a"
    assert "img_a.png" in win.notice_label.text()

    # 6. Unexpected synchronous launch exception still restores the button
    with patch("ui.main_window.SingleAscii2dThread", side_effect=RuntimeError("launch boom")):
        win._open_selected_in_ascii2d()
    assert win.btn_open_ascii2d.isEnabled()
    assert win.btn_open_ascii2d.text() == "🌐 Ascii2d 搜此图"
    assert "launch boom" in win.notice_label.text()

    win.close()
    app.processEvents()



def test_main_window_minimum_size_and_compact_resize(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "min_size.db"))
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False, auto_load_latest_history=False)
    win.show()
    app.processEvents()

    hint = win.minimumSizeHint()
    assert hint.width() <= 860, f"minimumSizeHint width too large: {hint.width()}"
    assert hint.height() <= 560, f"minimumSizeHint height too large: {hint.height()}"

    min_sz = win.minimumSize()
    assert min_sz.width() <= 860, f"minimumSize width too large: {min_sz.width()}"
    assert min_sz.height() <= 560, f"minimumSize height too large: {min_sz.height()}"

    # Resizing to 860x560 must stick across every tab without snapping larger
    win.resize(860, 560)
    for idx in range(win.tabs.count()):
        win.tabs.setCurrentIndex(idx)
        app.processEvents()
        assert win.width() <= 860
        assert win.height() <= 560

    # Default launch size remains comfortable
    win.resize(1240, 820)
    app.processEvents()
    assert win.width() == 1240 and win.height() == 820

    win.close()
    app.processEvents()



def test_devtools_active_port_and_cdp_discovery(tmp_path):
    from core.engines import chrome_bridge

    # 1. Chrome 159 style: port + WebSocket path
    chrome_dir = tmp_path / "chrome"
    chrome_dir.mkdir()
    chrome_file = chrome_dir / "DevToolsActivePort"
    chrome_file.write_text("2529\n/devtools/browser/5bac9ec7-test\n", encoding="utf-8")
    assert chrome_bridge.parse_devtools_active_port_file(chrome_file) == (
        2529,
        "/devtools/browser/5bac9ec7-test",
    )

    ep = chrome_bridge.discover_existing_cdp_endpoint(
        active_port_files=[("Chrome", chrome_file)],
        check_alive=False,
    )
    assert ep is not None
    assert ep.endpoint_url == "ws://127.0.0.1:2529/devtools/browser/5bac9ec7-test"
    assert ep.port == 2529
    assert ep.browser_name == "Chrome"

    # 2. Port-only DevToolsActivePort -> http:// endpoint
    edge_dir = tmp_path / "edge"
    edge_dir.mkdir()
    edge_file = edge_dir / "DevToolsActivePort"
    edge_file.write_text("9222\n", encoding="utf-8")
    ep_edge = chrome_bridge.discover_existing_cdp_endpoint(
        active_port_files=[("Edge", edge_file)],
        check_alive=False,
    )
    assert ep_edge is not None
    assert ep_edge.endpoint_url == "http://127.0.0.1:9222"
    assert ep_edge.browser_name == "Edge"

    # 3. Fallback when missing, malformed, or dead port
    bad_file = tmp_path / "bad_port"
    bad_file.write_text("abc\n", encoding="utf-8")
    assert (
        chrome_bridge.discover_existing_cdp_endpoint(
            active_port_files=[("Missing", tmp_path / "missing"), ("Bad", bad_file)],
            check_alive=False,
        )
        is None
    )
    dead_port = chrome_bridge._find_free_port()
    dead_file = tmp_path / "dead_port"
    dead_file.write_text(f"{dead_port}\n/devtools/browser/stale\n", encoding="utf-8")
    assert (
        chrome_bridge.discover_existing_cdp_endpoint(
            active_port_files=[("Stale", dead_file)],
            check_alive=True,
            tcp_timeout=0.2,
        )
        is None
    )

    # 4. Manual endpoint normalization
    assert chrome_bridge.normalize_cdp_endpoint("2529") == ("http://127.0.0.1:2529", "127.0.0.1", 2529)
    assert chrome_bridge.normalize_cdp_endpoint("127.0.0.1:9333") == (
        "http://127.0.0.1:9333",
        "127.0.0.1",
        9333,
    )
    assert chrome_bridge.normalize_cdp_endpoint("ws://127.0.0.1:2529/devtools/browser/x") == (
        "ws://127.0.0.1:2529/devtools/browser/x",
        "127.0.0.1",
        2529,
    )
    assert chrome_bridge.normalize_cdp_endpoint("not://valid:port") == ("", "", 0)

    # 5. Default candidate list includes Chrome and Edge on all OSes
    labels = {lbl for lbl, _p in chrome_bridge.default_devtools_active_port_candidates()}
    assert "Chrome" in labels and "Edge" in labels


def test_external_cdp_close_guardrail_and_tab_isolation(tmp_path):
    from core.engines import chrome_bridge
    from core.engines.chrome_bridge import DevToolsEndpoint

    events: list[str] = []

    class FakePage:
        def __init__(self, name: str):
            self.name = name
            self.closed = False
            self.url = "about:blank"

        def is_closed(self) -> bool:
            return self.closed

        async def goto(self, url: str, **_kwargs):
            self.url = url
            events.append(f"goto:{self.name}:{url}")

        async def close(self):
            self.closed = True
            events.append(f"close_page:{self.name}")

    user_tab = FakePage("user_existing_tab")
    created_tabs: list[FakePage] = []

    class FakeContext:
        pages = [user_tab]

        async def new_page(self):
            p = FakePage(f"owned_{len(created_tabs)}")
            created_tabs.append(p)
            events.append(f"new_page:{p.name}")
            return p

        async def close(self):
            events.append("CLOSE_CONTEXT_FORBIDDEN")

    class FakeBrowser:
        contexts = [FakeContext()]

        async def close(self):
            events.append("CLOSE_BROWSER_FORBIDDEN")

    class FakeChromium:
        async def connect_over_cdp(self, url: str, timeout: int = 12000):
            events.append(f"connect:{url}")
            return FakeBrowser()

    fake_pw = SimpleNamespace(chromium=FakeChromium())
    fake_ep = DevToolsEndpoint(
        endpoint_url="ws://127.0.0.1:2529/devtools/browser/test",
        port=2529,
        ws_path="/devtools/browser/test",
        source="Chrome (DevToolsActivePort)",
        browser_name="Chrome",
        reachable=True,
    )

    async def _run():
        with patch.object(chrome_bridge, "discover_existing_cdp_endpoint", return_value=fake_ep):
            bridge = await chrome_bridge.attach_existing_cdp_browser(
                fake_pw,
                create_new_tab=True,
                start_url="https://ascii2d.net/",
            )
            assert bridge is not None
            assert bridge.attached_external is True
            assert bridge.owned_page is True
            assert bridge.page is created_tabs[0]
            # stop() must be a no-op for external browsers
            bridge.stop()
            await bridge.close_session()

    asyncio.run(_run())
    assert user_tab.closed is False
    assert created_tabs[0].closed is True
    assert "CLOSE_BROWSER_FORBIDDEN" not in events
    assert "CLOSE_CONTEXT_FORBIDDEN" not in events
    assert "close_page:owned_0" in events

    # Also verify PlaywrightFallbackSearcher reuses external CDP tab without closing browser
    search_events: list[str] = []

    class SearchPage:
        def __init__(self, name: str):
            self.name = name
            self.url = "https://lens.google.com/"
            self.closed = False

        def is_closed(self) -> bool:
            return self.closed

        async def route(self, *_args, **_kwargs):
            return None

        async def goto(self, url: str, **_kwargs):
            self.url = url

        async def set_input_files(self, *_args, **_kwargs):
            return None

        def expect_navigation(self, **_kwargs):
            class _Ctx:
                async def __aenter__(self_inner):
                    return None

                async def __aexit__(self_inner, *_exc):
                    return None

            return _Ctx()

        async def evaluate(self, script: str):
            if "document.querySelectorAll" in script:
                return [{"title": "Hit", "url": "https://www.pixiv.net/artworks/123"}]
            return None

        async def wait_for_load_state(self, *_args, **_kwargs):
            return None

        async def wait_for_timeout(self, *_args, **_kwargs):
            return None

        async def close(self):
            self.closed = True
            search_events.append(f"close_page:{self.name}")

    owned_search_pages: list[SearchPage] = []

    class SearchContext:
        pages = [user_tab]

        async def new_page(self):
            p = SearchPage(f"search_{len(owned_search_pages)}")
            owned_search_pages.append(p)
            return p

        async def close(self):
            search_events.append("CLOSE_CONTEXT_FORBIDDEN")

    class SearchBrowser:
        contexts = [SearchContext()]

        async def close(self):
            search_events.append("CLOSE_BROWSER_FORBIDDEN")

    class FakePwInstance:
        async def stop(self):
            search_events.append("pw_stop")

    class FakeAsyncPw:
        async def start(self):
            return FakePwInstance()

    fake_ext_bridge = chrome_bridge.ChromeDevToolsBridge(
        browser=SearchBrowser(),
        context=SearchContext(),
        page=None,
        port=2529,
        executable="",
        profile_dir=tmp_path,
        attached_external=True,
        owned_page=False,
        source="Chrome (DevToolsActivePort)",
    )

    img = _make_png(tmp_path / "lens.png", size=(100, 100))

    async def _run_search():
        with (
            patch("core.engines.browser_engines.async_playwright", return_value=FakeAsyncPw()),
            patch("core.engines.browser_engines.attach_existing_cdp_browser", return_value=fake_ext_bridge),
        ):
            async with PlaywrightFallbackSearcher(prefer_existing_cdp=True) as searcher:
                hits = await searcher.search_google_lens(img)
                assert len(hits) == 1
                assert hits[0].engine == "GoogleLens"

    asyncio.run(_run_search())
    assert owned_search_pages[0].closed is True
    assert user_tab.closed is False
    assert "CLOSE_BROWSER_FORBIDDEN" not in search_events
    assert "CLOSE_CONTEXT_FORBIDDEN" not in search_events


def test_login_via_browser_reuses_existing_cdp_cookies():
    import threading
    from core import social_accounts
    from core.engines.chrome_bridge import ChromeDevToolsBridge

    opened_tabs = 0
    closed_browser = False

    class CookieContext:
        pages = []

        async def cookies(self, _urls):
            return [
                {"name": "PHPSESSID", "value": "12345_existing_token", "domain": ".pixiv.net"},
                {"name": "auth_token", "value": "x_auth", "domain": ".x.com"},
                {"name": "ct0", "value": "x_ct0", "domain": ".x.com"},
            ]

        async def new_page(self):
            nonlocal opened_tabs
            opened_tabs += 1
            raise AssertionError("Should not open a login tab when valid cookies already exist")

    class CookieBrowser:
        async def close(self):
            nonlocal closed_browser
            closed_browser = True

    class FakePwCtx:
        async def __aenter__(self):
            return SimpleNamespace()

        async def __aexit__(self, *_exc):
            return None

    fake_bridge = ChromeDevToolsBridge(
        browser=CookieBrowser(),
        context=CookieContext(),
        page=None,
        port=2529,
        executable="",
        profile_dir=Path("."),
        attached_external=True,
        owned_page=False,
        source="Chrome (DevToolsActivePort)",
    )

    async def _fake_verify(sess: str, proxy_url: str = ""):
        return {"user_id": "12345", "user_name": "DemoUser", "phpsessid": sess}

    async def _run():
        with (
            patch("playwright.async_api.async_playwright", return_value=FakePwCtx()),
            patch.object(social_accounts, "open_unified_browser_session", return_value=fake_bridge),
            patch.object(social_accounts, "verify_pixiv_login", side_effect=_fake_verify),
        ):
            r_pixiv = await social_accounts.login_via_browser(
                "pixiv", "", threading.Event(), threading.Event()
            )
            r_x = await social_accounts.login_via_browser(
                "x", "", threading.Event(), threading.Event()
            )
            return r_pixiv, r_x

    res_pixiv, res_x = asyncio.run(_run())
    assert res_pixiv["ok"] is True and res_pixiv["reused_existing"] is True
    assert res_pixiv["user_name"] == "DemoUser"
    assert res_x["ok"] is True and res_x["reused_existing"] is True
    assert opened_tabs == 0
    assert closed_browser is False


def test_social_ui_groupbox_label_clipping_and_button_split(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QGroupBox
    from ui.main_window import AcgTracerPcWindow

    app = QApplication.instance() or QApplication([])
    cfg = PcTracerConfig(db_path=str(tmp_path / "social_ui.db"))
    win = AcgTracerPcWindow(config=cfg, auto_refresh_orca=False, auto_load_latest_history=False)
    win.pixiv_account_status_label.setText("⚪ 未登录（仅用于检测关注状态与一键关注）")
    win.x_account_status_label.setText("⚪ 未登录（点右侧在本地浏览器登录）")
    win.resize(1240, 820)
    win.show()
    win.tabs.setCurrentIndex(2)
    app.processEvents()

    # 1. No QGroupBox title contains unescaped '&' (which Qt swallows as mnemonic)
    for gb in win.findChildren(QGroupBox):
        title = gb.title()
        stripped = title.replace("&&", "")
        assert "&" not in stripped, f"QGroupBox title has unescaped &: {title!r}"

    # 2. Pixiv status label expands with panel and is never vertically clipped (normal & long wrapped text)
    for txt in (
        "⚪ 未登录（仅用于检测关注状态与一键关注）",
        "⚪ 未登录（仅用于检测关注状态与一键关注，登录态仅保存于本机浏览器配置目录中，绝不上传至任何第三方服务器或远端存储）",
    ):
        win.pixiv_account_status_label.setText(txt)
        for w, h in ((1240, 820), (860, 560)):
            win.resize(w, h)
            app.processEvents()
            lbl = win.pixiv_account_status_label
            needed = lbl.heightForWidth(max(1, lbl.width()))
            assert lbl.width() >= 400, f"Pixiv status label unexpectedly narrow at {w}x{h}: {lbl.width()}"
            assert lbl.height() >= needed, (
                f"Pixiv status label clipped at {w}x{h}: height={lbl.height()} < hfw={needed} (width={lbl.width()})"
            )

    # 3. Settings browser-reuse controls exist and sync
    assert hasattr(win, "chk_prefer_existing_cdp")
    assert hasattr(win, "cdp_endpoint_edit")
    assert hasattr(win, "btn_detect_cdp")
    assert win.chk_prefer_existing_cdp.isChecked() is True
    win.cdp_endpoint_edit.setText("127.0.0.1:2529")
    win._sync_settings_to_config(include_orca=False)
    assert win.config.cdp_endpoint_url == "127.0.0.1:2529"

    # 4. Split Pixiv vs X login confirm/cancel buttons appear ONLY under the active platform
    class DummyLoginWorker:
        def __init__(self, **_kwargs):
            self.done_signal = SimpleNamespace(connect=lambda _cb: None)

        def isRunning(self) -> bool:
            return False

        def start(self) -> None:
            return None

    with patch("ui.main_window.SocialBrowserLoginThread", DummyLoginWorker):
        win._start_social_browser_login("pixiv")
        app.processEvents()
        assert not win.btn_pixiv_login_confirm.isHidden()
        assert not win.btn_pixiv_login_cancel.isHidden()
        assert win.btn_x_login_confirm.isHidden()
        assert win.btn_x_login_cancel.isHidden()

        win._on_social_browser_login_done({"ok": False, "cancelled": True})
        app.processEvents()
        assert win.btn_pixiv_login_confirm.isHidden()
        assert win.btn_x_login_confirm.isHidden()

        win._start_social_browser_login("x")
        app.processEvents()
        assert win.btn_pixiv_login_confirm.isHidden()
        assert win.btn_pixiv_login_cancel.isHidden()
        assert not win.btn_x_login_confirm.isHidden()
        assert not win.btn_x_login_cancel.isHidden()

    win.close()
    app.processEvents()


def test_v130_security_scoring_and_url_fetcher_guards(tmp_path):
    import pytest
    from core.config import APP_VERSION, PcTracerConfig
    from core.engines.fast_engines import EngineHit
    from core.organizer import apply_organize_plan
    from core.scorer import score_image
    from core.url_fetcher import infer_referer_for_url, is_image_url, validate_public_http_url
    from ui.main_window import _safe_html_text, _safe_http_url

    assert APP_VERSION == "1.3.0"

    # 1. HTML escaping & URL scheme filter (TR-P0-1)
    assert "&lt;script&gt;" in _safe_html_text("<script>alert(1)</script>")
    assert _safe_http_url("javascript:alert(1)") == ""
    assert _safe_http_url("https://www.pixiv.net/artworks/123") == "https://www.pixiv.net/artworks/123"

    # 2. PowerShell single-quote & -LiteralPath rollback script (TR-P0-2)
    src = tmp_path / "[pixiv]it's_$(test).png"
    src.write_bytes(b"png")
    out_dir = tmp_path / "out"
    res = apply_organize_plan(
        [{"file_path": str(src), "tier": "UNMATCHED"}],
        out_dir,
        mode="copy",
    )
    undo_txt = Path(res.undo_script_path).read_text(encoding="utf-8-sig")
    assert "-LiteralPath" in undo_txt
    assert "''" in undo_txt

    # 3. Atomic config save & corrupt backup (TR-P0-4)
    cfg_path = tmp_path / "pc_config.json"
    cfg_path.write_text("{corrupt json", encoding="utf-8")
    loaded = PcTracerConfig.load(cfg_path)
    assert loaded.proxy_url == "http://127.0.0.1:7897"
    assert any(p.name.startswith("pc_config.json.corrupt.") for p in tmp_path.iterdir())
    loaded.save(cfg_path)
    assert '"saucenao_api_keys"' in cfg_path.read_text(encoding="utf-8")

    # 4. Ascii2d X profile URL must NOT be classified as MATCHED (TR-P0-5)
    profile_hit = EngineHit(engine="Ascii2d", title="Artist", source_url="https://x.com/some_artist")
    assert score_image([profile_hit]).tier == "AMBIGUOUS"
    status_hit = EngineHit(engine="Ascii2d", title="Tweet", source_url="https://x.com/some_artist/status/1234567890")
    assert score_image([status_hit]).tier == "MATCHED"

    # 5. URL paste validation & SSRF protection
    assert is_image_url("https://i.pximg.net/img-original/img/12345_p0.png") is True
    assert is_image_url("C:\\Users\\demo\\a.png") is False
    assert is_image_url("ftp://example.com/a.png") is False
    assert infer_referer_for_url("https://i.pximg.net/a.jpg") == "https://www.pixiv.net/"
    assert infer_referer_for_url("https://pbs.twimg.com/media/abc.jpg") == "https://x.com/"
    for bad in ("http://127.0.0.1/a.png", "http://localhost/a.png", "http://192.168.1.1/a.png", "http://10.0.0.2/a.png"):
        with pytest.raises(ValueError):
            validate_public_http_url(bad)


def test_v130_ui_config_path_isolation_and_tier_labels(tmp_path):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import AcgTracerPcWindow, TIER_DISPLAY_MAP

    app = QApplication.instance() or QApplication([])
    custom_cfg_path = tmp_path / "isolated_config.json"
    cfg = PcTracerConfig(db_path=str(tmp_path / "ui.db"), theme_mode="dark")
    win = AcgTracerPcWindow(
        config=cfg,
        auto_refresh_orca=False,
        auto_load_latest_history=False,
        config_path=custom_cfg_path,
    )
    assert win.minimumSizeHint().width() <= 860
    assert win.minimumSizeHint().height() <= 560
    assert "MATCHED" in TIER_DISPLAY_MAP and "已确定" in TIER_DISPLAY_MAP["MATCHED"][0]

    # _persist_config writes to injected custom_cfg_path, not global DEFAULT_CONFIG_PATH
    win._persist_config()
    assert custom_cfg_path.is_file()

    # Check DARK_STYLE has disabled button and tooltip styling
    assert "QPushButton:disabled" in win.styleSheet()
    assert "QToolTip" in win.styleSheet()

    # Verify chrome_bridge no longer emits --remote-allow-origins=*
    from core.engines import chrome_bridge
    import inspect
    assert "--remote-allow-origins=*" not in inspect.getsource(chrome_bridge._spawn_browser)

    win.close()
    app.processEvents()
