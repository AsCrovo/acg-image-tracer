"""Configuration persistence for PC Batch ACG Image Tracer."""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

INSTALLED_MARKER_FILES = ("installed.marker", "unins000.exe")
LEGACY_USER_DATA_ENTRIES = (
    "pc_config.json",
    "pc_tracer.db",
    "pc_tracer.db-wal",
    "pc_tracer.db-shm",
    "browser_profile",
    "ascii2d_chrome_profile",
    "ascii2d_browser_profile",
    "social_browser_profile",
)


def _default_local_app_data() -> Path | None:
    raw = os.environ.get("LOCALAPPDATA", "").strip()
    if raw:
        return Path(raw)
    if sys.platform == "win32":
        return Path.home() / "AppData" / "Local"
    return None


def _is_installed_dir(exe_dir: Path, local_app_data: Path | None = None) -> bool:
    """Return True when the frozen executable resides in a standard installer directory."""
    if any((exe_dir / marker).is_file() for marker in INSTALLED_MARKER_FILES):
        return True
    if sys.platform == "win32" or local_app_data is not None:
        lad = local_app_data or _default_local_app_data()
        if lad is not None:
            try:
                resolved_exe = exe_dir.resolve()
                programs_root = (lad / "Programs").resolve()
                if resolved_exe == programs_root / "AcgImageTracerPC" or (
                    programs_root in resolved_exe.parents
                    and resolved_exe.name.lower() == "acgimagetracerpc"
                ):
                    return True
            except Exception:
                pass
    return False


def _rewrite_migrated_db_path(config_path: Path, legacy_dir: Path, target_dir: Path) -> None:
    """If migrated pc_config.json pointed at legacy_dir/pc_tracer.db, repoint it to target_dir."""
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return
        db_raw = str(raw.get("db_path") or "").strip()
        if not db_raw:
            return
        if Path(db_raw).resolve() == (legacy_dir / "pc_tracer.db").resolve():
            raw["db_path"] = str(target_dir / "pc_tracer.db")
            config_path.write_text(
                json.dumps(raw, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
    except Exception:
        pass


def migrate_legacy_user_data(legacy_dir: Path, target_dir: Path) -> list[str]:
    """
    Safely copy legacy user data from an install directory into the persistent data dir
    without overwriting existing files in target_dir or deleting legacy source files.
    """
    legacy_resolved = legacy_dir.resolve()
    target_resolved = target_dir.resolve()
    if legacy_resolved == target_resolved or not legacy_resolved.is_dir():
        return []

    migrated: list[str] = []
    for name in LEGACY_USER_DATA_ENTRIES:
        src = legacy_resolved / name
        dst = target_resolved / name
        if not src.exists() or dst.exists():
            continue
        try:
            target_resolved.mkdir(parents=True, exist_ok=True)
            if src.is_dir():
                shutil.copytree(src, dst)
            else:
                shutil.copy2(src, dst)
                if name == "pc_config.json":
                    _rewrite_migrated_db_path(dst, legacy_resolved, target_resolved)
            migrated.append(name)
        except Exception:
            continue
    return migrated


def resolve_runtime_paths(
    frozen: bool | None = None,
    executable: Path | None = None,
    meipass: Path | None = None,
    local_app_data: Path | None = None,
) -> tuple[Path, Path, Path, Path]:
    """
    Resolve (data_dir, resource_dir, pc_cli_path, server_cli_path) for source,
    repo-local frozen, portable frozen, and installed Windows builds.
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if is_frozen:
        exe_dir = (executable or Path(sys.executable)).resolve().parent
        res_dir = (meipass or Path(getattr(sys, "_MEIPASS", exe_dir))).resolve()
        parent_pc_dir = exe_dir.parent.parent
        repo_pc_dir = parent_pc_dir if (parent_pc_dir / "pc_cli.py").is_file() else None
        if repo_pc_dir is not None:
            data_dir = repo_pc_dir
        elif _is_installed_dir(exe_dir, local_app_data=local_app_data):
            lad = local_app_data or _default_local_app_data()
            data_dir = (lad / "AcgImageTracerPC") if lad is not None else exe_dir
        else:
            data_dir = exe_dir
        pc_cli_path = (repo_pc_dir / "pc_cli.py") if repo_pc_dir else (exe_dir / "pc_cli.py")
        server_candidate = repo_pc_dir.parent / "server" / "tracer_cli.py" if repo_pc_dir else None
        server_cli_path = (
            server_candidate
            if (server_candidate is not None and server_candidate.is_file())
            else (exe_dir / "server" / "tracer_cli.py")
        )
        return data_dir, res_dir, pc_cli_path, server_cli_path

    src_pc_dir = Path(__file__).resolve().parent.parent
    return (
        src_pc_dir,
        src_pc_dir,
        src_pc_dir / "pc_cli.py",
        src_pc_dir.parent / "server" / "tracer_cli.py",
    )


APP_VERSION = "1.3.0"
APP_DIR, RESOURCE_DIR, PC_CLI_PATH, SERVER_CLI_PATH = resolve_runtime_paths()
DEFAULT_CONFIG_PATH = APP_DIR / "pc_config.json"


def parse_api_keys(raw: str | list[str] | None) -> list[str]:
    """Parse single/multi-line/comma-separated API keys, skipping blank and comment lines."""
    if raw is None:
        return []
    raw_lines = raw if isinstance(raw, list) else str(raw).splitlines()
    tokens: list[str] = []
    for line in raw_lines:
        stripped = str(line).strip()
        if not stripped or stripped.startswith("#"):
            continue
        for part in re.split(r"[,，;\s]+", stripped):
            clean = part.strip()
            if clean and not clean.startswith("#"):
                tokens.append(clean)
    return list(dict.fromkeys(tokens))


@dataclass(slots=True)
class PcTracerConfig:
    """User-configurable settings for batch search, organization, and Orca agent dispatch."""

    proxy_url: str = "http://127.0.0.1:7897"
    saucenao_api_key: str = ""
    saucenao_api_keys: list[str] = field(default_factory=list)
    saucenao_auto_pause_on_rate_limit: bool = True
    saucenao_rate_limit_cooldown_sec: float = 35.0
    enabled_fast_engines: list[str] = field(
        default_factory=lambda: [
            "saucenao",
            "tracemoe",
            "ascii2d",
            "iqdb",
            "soutubot",
            "animetrace",
            "copyseeker",
            "baidu",
        ]
    )
    enable_browser_fallback: bool = True
    enabled_browser_engines: list[str] = field(
        default_factory=lambda: ["google_lens", "yandex", "ascii2d"]
    )
    browser_headless: bool = True
    prefer_existing_cdp: bool = True
    cdp_endpoint_url: str = ""
    use_system_chrome: bool = True
    browser_executable: str = ""
    chrome_profile_dir: str = ""
    max_concurrency: int = 3
    skip_reverse_search_on_filename_match: bool = True
    enrich_filename_metadata: bool = True
    enable_thumbnail_dhash_verify: bool = True
    thumbnail_max_hamming: int = 12
    ehentai_cookies: str = ""
    write_metadata_on_organize: bool = True
    organize_mode: str = "copy"  # "copy" | "move" | "report_only"
    theme_mode: str = "dark"  # "dark" | "light"
    default_output_dir: str = ""
    db_path: str = str(APP_DIR / "pc_tracer.db")

    # Social account linkage settings (kept strictly local on disk)
    pixiv_phpsessid: str = ""
    pixiv_account_name: str = ""
    x_account_linked: bool = False
    auto_check_follow_status: bool = True

    # Orca CLI integration settings
    orca_executable: str = "orca"
    orca_default_agent: str = ""
    orca_default_model: str = ""
    orca_default_effort: str = ""
    orca_default_surface: str = "auto"  # "auto" | "chat" | "terminal"
    orca_default_worktree: str = ""
    orca_focus_on_launch: bool = True
    custom_presets: dict[str, str] = field(default_factory=dict)

    def resolved_saucenao_api_keys(self) -> list[str]:
        combined = parse_api_keys(self.saucenao_api_keys) + parse_api_keys(self.saucenao_api_key)
        return list(dict.fromkeys(combined))

    def resolved_orca_command(self) -> str:
        env_cmd = os.environ.get("ORCA_CLI_COMMAND", "").strip()
        if env_cmd:
            return env_cmd
        return self.orca_executable.strip() or "orca"

    def resolved_chrome_profile_dir(self) -> Path:
        raw = (self.chrome_profile_dir or "").strip()
        return Path(raw).expanduser() if raw else APP_DIR / "browser_profile"

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(asdict(self), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(prefix=".cfg_", suffix=".tmp", dir=str(path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, path)
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

    @classmethod
    def load(cls, path: Path = DEFAULT_CONFIG_PATH) -> PcTracerConfig:
        if not path.is_file():
            return cls()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return cls()
            valid = {f.name for f in cls.__dataclass_fields__.values()}
            filtered = {k: v for k, v in raw.items() if k in valid}
            return cls(**filtered)
        except Exception:
            try:
                backup = path.with_name(f"{path.name}.corrupt.{int(time.time())}")
                shutil.copy2(path, backup)
            except OSError:
                pass
            return cls()
