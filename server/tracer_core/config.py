"""Configuration loader for ACG Image Tracer server and CLI."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path


def parse_saucenao_keys(raw: str | list[str] | None) -> list[str]:
    """Parse single or multiple SauceNAO API keys separated by commas/whitespace/newlines."""
    if raw is None:
        return []
    lines = raw if isinstance(raw, list) else str(raw).splitlines()
    out: list[str] = []
    for line in lines:
        stripped = str(line).strip()
        if not stripped or stripped.startswith("#"):
            continue
        for part in re.split(r"[,，;\s]+", stripped):
            clean = part.strip()
            if clean and not clean.startswith("#"):
                out.append(clean)
    return list(dict.fromkeys(out))


def _read_dotenv_key(env_path: Path, key: str) -> str:
    """Read a single key from a .env file if it exists and is readable."""
    if not env_path.is_file():
        return ""
    try:
        for raw_line in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            if k.strip() == key:
                return v.strip().strip('"').strip("'")
    except OSError:
        return ""
    return ""


@dataclass(slots=True)
class TracerConfig:
    """Runtime configuration for ACG Image Tracer."""

    listen_host: str = "127.0.0.1"
    listen_port: int = 8090
    api_token: str = ""
    aistudio_base_url: str = "http://127.0.0.1:2048/v1"
    aistudio_native_base_url: str = "http://127.0.0.1:2048/v1beta"
    aistudio_api_key: str = ""
    flash_model: str = "gemini-2.5-flash"
    pro_model: str = "gemini-2.5-pro"
    outbound_proxy: str = "http://127.0.0.1:7897"
    db_path: str = "./tracer_cache.db"
    saucenao_api_key: str = ""
    saucenao_api_keys: list[str] = field(default_factory=list)
    max_image_bytes: int = 8 * 1024 * 1024
    cache_max_hamming: int = 4

    def resolved_saucenao_api_keys(self) -> list[str]:
        combined = parse_saucenao_keys(self.saucenao_api_keys) + parse_saucenao_keys(self.saucenao_api_key)
        return list(dict.fromkeys(combined))


def load_config() -> TracerConfig:
    """Load configuration from environment variables with sensible defaults.

    SauceNAO API Keys (``SAUCENAO_API_KEY`` / ``SAUCENAO_API_KEYS``, comma-separated)
    are optional. To obtain a free key, register or log in at
    https://saucenao.com/user.php, then open https://saucenao.com/user.php?page=search-api
    and copy the API Key shown there. Free accounts are subject to per-30-second and
    daily request limits, so several keys can be configured for automatic rotation.
    """
    api_key = os.environ.get("AISTUDIO_API_KEY", "").strip()
    if not api_key:
        env_file = Path(os.environ.get("AISTUDIO_ENV_FILE", "/var/lib/aistudio2api/.env"))
        api_key = _read_dotenv_key(env_file, "PROXY_API_KEY")

    saucenao_keys = list(
        dict.fromkeys(
            parse_saucenao_keys(os.environ.get("SAUCENAO_API_KEYS"))
            + parse_saucenao_keys(os.environ.get("SAUCENAO_API_KEY"))
        )
    )

    return TracerConfig(
        listen_host=os.environ.get("TRACER_LISTEN_HOST", "127.0.0.1").strip(),
        listen_port=int(os.environ.get("TRACER_LISTEN_PORT", "8090")),
        api_token=os.environ.get("TRACER_API_TOKEN", "").strip(),
        aistudio_base_url=os.environ.get("AISTUDIO_BASE_URL", "http://127.0.0.1:2048/v1").rstrip("/"),
        aistudio_native_base_url=os.environ.get(
            "AISTUDIO_NATIVE_BASE_URL", "http://127.0.0.1:2048/v1beta"
        ).rstrip("/"),
        aistudio_api_key=api_key,
        flash_model=os.environ.get("TRACER_FLASH_MODEL", "gemini-2.5-flash").strip(),
        pro_model=os.environ.get("TRACER_PRO_MODEL", "gemini-2.5-pro").strip(),
        outbound_proxy=os.environ.get("TRACER_OUTBOUND_PROXY", "http://127.0.0.1:7897").strip(),
        db_path=os.environ.get("TRACER_DB_PATH", "./tracer_cache.db").strip(),
        saucenao_api_key=saucenao_keys[0] if saucenao_keys else "",
        saucenao_api_keys=saucenao_keys,
        max_image_bytes=int(os.environ.get("TRACER_MAX_IMAGE_BYTES", str(8 * 1024 * 1024))),
        cache_max_hamming=int(os.environ.get("TRACER_CACHE_MAX_HAMMING", "4")),
    )
