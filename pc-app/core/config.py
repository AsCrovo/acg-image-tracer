"""Configuration persistence for PC Batch ACG Image Tracer."""

from __future__ import annotations

import json
import os
import re
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path


def resolve_runtime_paths(
    frozen: bool | None = None,
    executable: Path | None = None,
    meipass: Path | None = None,
) -> tuple[Path, Path, Path, Path]:
    """
    Resolve (data_dir, resource_dir, pc_cli_path, server_cli_path) for both
    normal Python execution and PyInstaller frozen executables.
    """
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else frozen
    if is_frozen:
        exe_dir = (executable or Path(sys.executable)).resolve().parent
        res_dir = (meipass or Path(getattr(sys, "_MEIPASS", exe_dir))).resolve()
        parent_pc_dir = exe_dir.parent.parent
        repo_pc_dir = parent_pc_dir if (parent_pc_dir / "pc_cli.py").is_file() else None
        data_dir = repo_pc_dir or exe_dir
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


APP_VERSION = "1.2.1"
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
        return Path(raw).expanduser() if raw else APP_DIR / "ascii2d_chrome_profile"

    def save(self, path: Path = DEFAULT_CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(asdict(self), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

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
            return cls()
