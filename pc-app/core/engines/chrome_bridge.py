"""Unified browser session manager: attach to existing Chrome/Edge CDP or launch a single persistent profile.

Safety guardrails for attaching to the user's own browser
---------------------------------------------------------
1. Chrome 136+ (verified on Chrome 159) built-in ``chrome://inspect/#remote-debugging``
   writes ``<User Data>/DevToolsActivePort`` (line 1: port, line 2: WebSocket path)
   and returns HTTP 404 on ``/json/version``.  We therefore probe TCP liveness and
   connect directly to ``ws://127.0.0.1:<port><ws_path>`` (or ``http://127.0.0.1:<port>``
   for classic ``--remote-debugging-port`` launches).
2. When attached to an external browser (``attached_external=True``), we NEVER close
   the browser or default context, and NEVER touch existing tabs.  Each operation
   opens its own tab (``context.new_page()``) and closes ONLY that owned tab on exit.
3. Passive status discovery never calls Playwright ``connect_over_cdp``, avoiding
   unwanted Chrome 159 permission popups during startup or Settings inspection.
4. If no remote-debugging browser is available or connection fails/is declined, we
   gracefully fall back to a single unified real Chrome/Edge profile directory
   (``<APP_DIR>/browser_profile``).
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from ..config import APP_DIR

logger = logging.getLogger(__name__)

DEFAULT_BROWSER_PROFILE_DIR = APP_DIR / "browser_profile"
DEFAULT_CHROME_PROFILE_DIR = DEFAULT_BROWSER_PROFILE_DIR  # backwards-compatible alias
_PORT_FILENAME = "devtools_port.txt"
_STARTUP_TIMEOUT_SEC = 30.0
_CDP_ACTIVE_BATCH_LOCK = threading.Lock()
_CDP_ACTIVE_BATCH_COUNT = 0


def set_cdp_batch_active(active: bool) -> None:
    """Track whether a batch browser task is currently occupying CDP tabs."""
    global _CDP_ACTIVE_BATCH_COUNT
    with _CDP_ACTIVE_BATCH_LOCK:
        if active:
            _CDP_ACTIVE_BATCH_COUNT += 1
        else:
            _CDP_ACTIVE_BATCH_COUNT = max(0, _CDP_ACTIVE_BATCH_COUNT - 1)


def is_cdp_batch_active() -> bool:
    """Return True while a batch search holds CDP tabs (used to defer background X checks)."""
    with _CDP_ACTIVE_BATCH_LOCK:
        return _CDP_ACTIVE_BATCH_COUNT > 0

_WINDOWS_BROWSER_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("chrome", r"Google\Chrome\Application\chrome.exe"),
    ("chrome", r"Google\Chrome Beta\Application\chrome.exe"),
    ("msedge", r"Microsoft\Edge\Application\msedge.exe"),
)


@dataclass(slots=True)
class DevToolsEndpoint:
    """Discovered live CDP endpoint (from DevToolsActivePort or explicit user config)."""

    endpoint_url: str
    port: int
    ws_path: str = ""
    source: str = ""
    browser_name: str = ""
    reachable: bool = False


def default_devtools_active_port_candidates() -> list[tuple[str, Path]]:
    """Return candidate (browser_label, DevToolsActivePort path) pairs for this OS."""
    candidates: list[tuple[str, Path]] = []
    if sys.platform == "win32":
        lad = os.environ.get("LOCALAPPDATA", "").strip()
        base = Path(lad) if lad else (Path.home() / "AppData" / "Local")
        candidates.extend(
            [
                ("Chrome", base / "Google" / "Chrome" / "User Data" / "DevToolsActivePort"),
                ("Chrome Beta", base / "Google" / "Chrome Beta" / "User Data" / "DevToolsActivePort"),
                ("Edge", base / "Microsoft" / "Edge" / "User Data" / "DevToolsActivePort"),
            ]
        )
    elif sys.platform == "darwin":
        app_sup = Path.home() / "Library" / "Application Support"
        candidates.extend(
            [
                ("Chrome", app_sup / "Google" / "Chrome" / "DevToolsActivePort"),
                ("Edge", app_sup / "Microsoft Edge" / "DevToolsActivePort"),
            ]
        )
    else:
        cfg = Path(os.environ.get("XDG_CONFIG_HOME") or (Path.home() / ".config"))
        candidates.extend(
            [
                ("Chrome", cfg / "google-chrome" / "DevToolsActivePort"),
                ("Chromium", cfg / "chromium" / "DevToolsActivePort"),
                ("Edge", cfg / "microsoft-edge" / "DevToolsActivePort"),
            ]
        )
    return candidates


def parse_devtools_active_port_file(path: Path) -> tuple[int, str]:
    """Parse Chrome/Edge ``DevToolsActivePort`` into ``(port, ws_path)``.

    Returns ``(0, "")`` when the file is missing, unreadable, or malformed.
    """
    try:
        raw_lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return 0, ""
    if not raw_lines:
        return 0, ""
    try:
        port = int(raw_lines[0].strip())
    except ValueError:
        return 0, ""
    if not (1 <= port <= 65535):
        return 0, ""
    ws_path = ""
    if len(raw_lines) >= 2:
        cand = raw_lines[1].strip()
        if cand.startswith("/"):
            ws_path = cand
    return port, ws_path


def normalize_cdp_endpoint(raw: str) -> tuple[str, str, int]:
    """Normalize a user-provided CDP address into ``(endpoint_url, host, port)``.

    Accepts ``ws://...``, ``wss://...``, ``http://...``, ``https://...``,
    ``127.0.0.1:2529``, or a bare port like ``2529``.  Returns ``("", "", 0)``
    if empty or invalid.
    """
    text = (raw or "").strip()
    if not text:
        return "", "", 0
    if text.isdigit():
        port = int(text)
        if 1 <= port <= 65535:
            return f"http://127.0.0.1:{port}", "127.0.0.1", port
        return "", "", 0
    if "://" not in text:
        text = f"http://{text}"
    parsed = urlparse(text)
    if parsed.scheme not in ("http", "https", "ws", "wss") or not parsed.hostname:
        return "", "", 0
    port = parsed.port
    if port is None:
        port = 443 if parsed.scheme in ("https", "wss") else 80
    if not (1 <= port <= 65535):
        return "", "", 0
    return text, parsed.hostname, port


def is_tcp_port_open(host: str, port: int, timeout: float = 0.8) -> bool:
    """Silent TCP liveness check (works even when Chrome 159 returns 404 on /json/version)."""
    if not host or not (1 <= port <= 65535):
        return False
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def discover_existing_cdp_endpoint(
    explicit_endpoint: str = "",
    *,
    active_port_files: list[tuple[str, Path]] | None = None,
    check_alive: bool = True,
    tcp_timeout: float = 0.8,
) -> DevToolsEndpoint | None:
    """Discover a live existing Chrome/Edge remote-debugging endpoint without triggering popups."""
    explicit = (explicit_endpoint or "").strip()
    if explicit:
        url, host, port = normalize_cdp_endpoint(explicit)
        if not url:
            return None
        alive = is_tcp_port_open(host, port, timeout=tcp_timeout) if check_alive else True
        if not alive:
            return None
        parsed = urlparse(url)
        ws_path = parsed.path if parsed.scheme in ("ws", "wss") else ""
        return DevToolsEndpoint(
            endpoint_url=url,
            port=port,
            ws_path=ws_path,
            source="手动指定 CDP",
            browser_name="CDP",
            reachable=True,
        )

    candidates = (
        active_port_files
        if active_port_files is not None
        else default_devtools_active_port_candidates()
    )
    for label, path in candidates:
        port, ws_path = parse_devtools_active_port_file(path)
        if port <= 0:
            continue
        alive = is_tcp_port_open("127.0.0.1", port, timeout=tcp_timeout) if check_alive else True
        if not alive:
            continue
        endpoint_url = (
            f"ws://127.0.0.1:{port}{ws_path}"
            if ws_path
            else f"http://127.0.0.1:{port}"
        )
        return DevToolsEndpoint(
            endpoint_url=endpoint_url,
            port=port,
            ws_path=ws_path,
            source=f"{label} ({path.name})",
            browser_name=label,
            reachable=True,
        )
    return None


def format_cdp_probe_summary(explicit_endpoint: str = "") -> str:
    """Return a concise, popup-free status string describing the discovered CDP state."""
    ep = discover_existing_cdp_endpoint(explicit_endpoint=explicit_endpoint, check_alive=True)
    if ep is None:
        if (explicit_endpoint or "").strip():
            return f"⚪ 无法连接指定的 CDP 地址：{explicit_endpoint.strip()}（将回退至统一专属配置目录）"
        return (
            "⚪ 未检测到已开启远程调试的 Chrome / Edge（将自动回退至统一专属配置目录）。"
            "可在 Chrome 打开 chrome://inspect/#remote-debugging 勾选 Allow remote debugging。"
        )
    mode = "WebSocket 直连" if ep.endpoint_url.startswith(("ws://", "wss://")) else "HTTP CDP"
    return f"🟢 已检测到 {ep.browser_name} 调试端口 127.0.0.1:{ep.port}（{mode} · {ep.source}）"


def _registry_browser_path(exe_name: str) -> str:
    """Read a browser install path from the per-machine App Paths registry key."""
    if sys.platform != "win32":
        return ""
    try:
        import winreg  # noqa: PLC0415 - Windows-only import
    except Exception:
        return ""
    key = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as handle:
                value, _ = winreg.QueryValueEx(handle, "")
                if value and Path(str(value)).is_file():
                    return str(value)
        except OSError:
            continue
    return ""


def resolve_browser_executable(explicit: str = "") -> str:
    """Return the path of a real Chrome/Edge binary, or an empty string if none is found."""
    candidate = (explicit or "").strip()
    if candidate and Path(candidate).is_file():
        return candidate

    if sys.platform == "win32":
        found = _registry_browser_path("chrome.exe")
        if found:
            return found
        roots = [
            os.environ.get("LOCALAPPDATA", ""),
            os.environ.get("PROGRAMFILES", ""),
            os.environ.get("PROGRAMFILES(X86)", ""),
        ]
        for root in roots:
            if not root:
                continue
            for _channel, rel in _WINDOWS_BROWSER_CANDIDATES:
                path = Path(root) / rel
                if path.is_file():
                    return str(path)
        found = _registry_browser_path("msedge.exe")
        if found:
            return found
        return ""

    for name in (
        "google-chrome",
        "google-chrome-stable",
        "chromium",
        "chromium-browser",
        "microsoft-edge",
    ):
        located = _which(name)
        if located:
            return located
    return ""


def _which(name: str) -> str:
    from shutil import which

    return which(name) or ""


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _devtools_version(port: int, timeout: float = 1.5) -> dict[str, Any] | None:
    """Return the DevTools /json/version payload for a live port, or None."""
    if port <= 0:
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", "replace"))
        return payload if isinstance(payload, dict) else None
    except (urllib.error.URLError, OSError, ValueError):
        return None


def _read_port_file(profile_dir: Path) -> int:
    try:
        raw = (profile_dir / _PORT_FILENAME).read_text(encoding="utf-8").strip()
        return int(raw)
    except (OSError, ValueError):
        return 0


def _write_port_file(profile_dir: Path, port: int) -> None:
    try:
        profile_dir.mkdir(parents=True, exist_ok=True)
        (profile_dir / _PORT_FILENAME).write_text(str(port), encoding="utf-8")
    except OSError:
        pass


@dataclass
class ChromeDevToolsBridge:
    """A live CDP attachment to either an existing user browser or a managed Chrome/Edge window."""

    browser: Any
    context: Any
    page: Any
    port: int
    executable: str
    profile_dir: Path
    process: subprocess.Popen[bytes] | None = None
    started_by_us: bool = False
    attached_external: bool = False
    owned_page: bool = False
    source: str = ""
    endpoint_url: str = ""

    def title(self) -> str:
        if self.attached_external and self.source:
            return self.source
        return Path(self.executable).name or "browser"

    async def close_session(self) -> None:
        """Close ONLY the tab we created.

        When attached to an external user browser, NEVER close the browser or
        default context and NEVER touch pre-existing tabs.
        """
        if self.owned_page and self.page is not None:
            with suppress(Exception):
                is_closed_fn = getattr(self.page, "is_closed", None)
                if not (callable(is_closed_fn) and is_closed_fn()):
                    await self.page.close()
            self.page = None
            self.owned_page = False
        if not self.attached_external:
            self.stop()

    def stop(self) -> None:
        """Close the browser only when this process started it; never terminate an external browser."""
        if self.attached_external or not self.started_by_us or self.process is None:
            return
        proc = self.process
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=8.0)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    try:
                        proc.wait(timeout=5.0)
                    except subprocess.TimeoutExpired:
                        pass
        except Exception as exc:  # pragma: no cover - best effort cleanup
            logger.debug("关闭系统浏览器失败: %s", exc)


def _spawn_browser(
    executable: str,
    profile_dir: Path,
    port: int,
    start_url: str,
    proxy_url: str,
) -> subprocess.Popen[bytes]:
    args = [
        executable,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={port}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate,MediaRouter",
    ]
    if proxy_url.strip() and proxy_url.strip().lower().startswith(("http://", "https://", "socks5://")):
        args.append(f"--proxy-server={proxy_url.strip()}")
    if start_url:
        args.append(start_url)

    creationflags = 0
    if sys.platform == "win32":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(  # noqa: S603 - explicit, user-provided browser binary
        args,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=creationflags,
    )


def _port_from_profile(profile_dir: Path) -> int:
    """Chrome records the live DevTools port in ``<profile>/DevToolsActivePort``."""
    port, _ws_path = parse_devtools_active_port_file(profile_dir / "DevToolsActivePort")
    return port


def _wait_for_devtools(port: int, process: subprocess.Popen[bytes] | None, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _devtools_version(port) is not None or is_tcp_port_open("127.0.0.1", port, timeout=0.4):
            return True
        if process is not None and process.poll() is not None:
            return False
        time.sleep(0.25)
    return False


async def attach_existing_cdp_browser(
    playwright: Any,
    *,
    explicit_endpoint: str = "",
    timeout_ms: int = 12_000,
    create_new_tab: bool = False,
    start_url: str = "",
    profile_dir: Path | str | None = None,
) -> ChromeDevToolsBridge | None:
    """Attempt to attach Playwright to an existing Chrome/Edge remote-debugging instance.

    Returns ``None`` if no live endpoint is found or connection fails/is declined.
    Never modifies or closes pre-existing tabs.
    """
    ep = discover_existing_cdp_endpoint(explicit_endpoint=explicit_endpoint, check_alive=True)
    if ep is None:
        return None
    try:
        browser = await playwright.chromium.connect_over_cdp(ep.endpoint_url, timeout=timeout_ms)
    except Exception as exc:
        logger.debug("连接已有浏览器 CDP 失败 (%s): %s", ep.endpoint_url, exc)
        return None

    contexts = getattr(browser, "contexts", None) or []
    context = contexts[0] if contexts else await browser.new_context()

    page = None
    owned_page = False
    if create_new_tab:
        page = await context.new_page()
        owned_page = True
        if start_url:
            try:
                await page.goto(start_url, wait_until="domcontentloaded", timeout=30_000)
            except Exception as exc:
                logger.debug("在已有浏览器新标签打开 %s 失败: %s", start_url, exc)

    return ChromeDevToolsBridge(
        browser=browser,
        context=context,
        page=page,
        port=ep.port,
        executable="",
        profile_dir=Path(profile_dir) if profile_dir else DEFAULT_BROWSER_PROFILE_DIR,
        process=None,
        started_by_us=False,
        attached_external=True,
        owned_page=owned_page,
        source=ep.source,
        endpoint_url=ep.endpoint_url,
    )


async def open_system_chrome(
    playwright: Any,
    *,
    profile_dir: Path | str = DEFAULT_BROWSER_PROFILE_DIR,
    proxy_url: str = "",
    executable: str = "",
    start_url: str = "https://ascii2d.net/",
    reuse_existing: bool = True,
    create_new_tab: bool = False,
) -> ChromeDevToolsBridge:
    """
    Start (or re-attach to) our managed Chrome/Edge instance backed by the unified profile dir.

    Raises ``RuntimeError`` with an actionable message when no usable browser is
    available so callers can fall back gracefully.
    """
    profile_path = Path(profile_dir).expanduser().resolve()
    profile_path.mkdir(parents=True, exist_ok=True)

    process: subprocess.Popen[bytes] | None = None
    started_by_us = False
    port = 0

    if reuse_existing:
        saved = _read_port_file(profile_path)
        if saved and (_devtools_version(saved) is not None or is_tcp_port_open("127.0.0.1", saved, timeout=0.5)):
            port = saved
            logger.debug("复用已有专属系统浏览器 CDP 端口 %s", port)

    if port == 0:
        exe = resolve_browser_executable(executable)
        if not exe:
            raise RuntimeError(
                "未找到本机 Chrome / Edge。请安装 Chrome，或在设置页手动填写浏览器可执行文件路径。"
            )
        port = _find_free_port()
        process = _spawn_browser(exe, profile_path, port, start_url, proxy_url)
        started_by_us = True
        if not _wait_for_devtools(port, process, _STARTUP_TIMEOUT_SEC):
            with _suppress_all():
                process.terminate()
            raise RuntimeError(
                "系统浏览器未能开启调试端口（可能被安全软件拦截，或该配置目录正被另一个窗口占用）。"
            )
        _write_port_file(profile_path, port)
        exe_for_report = exe
    else:
        exe_for_report = resolve_browser_executable(executable)

    endpoint_url = f"http://127.0.0.1:{port}"
    browser = await playwright.chromium.connect_over_cdp(endpoint_url)
    contexts = getattr(browser, "contexts", None) or []
    if contexts:
        context = contexts[0]
    else:  # pragma: no cover - CDP always exposes the default context
        context = await browser.new_context()

    owned_page = False
    page = None
    if create_new_tab:
        page = await context.new_page()
        owned_page = True
    else:
        for candidate in context.pages:
            if start_url and start_url.rstrip("/") in str(getattr(candidate, "url", "") or ""):
                page = candidate
                break
        if page is None:
            page = context.pages[0] if context.pages else await context.new_page()
            if not context.pages:
                owned_page = True

    if start_url and start_url.rstrip("/") not in str(getattr(page, "url", "") or ""):
        try:
            await page.goto(start_url, wait_until="domcontentloaded", timeout=30_000)
        except Exception as exc:
            logger.debug("系统浏览器打开 %s 失败: %s", start_url, exc)

    return ChromeDevToolsBridge(
        browser=browser,
        context=context,
        page=page,
        port=port,
        executable=exe_for_report,
        profile_dir=profile_path,
        process=process,
        started_by_us=started_by_us,
        attached_external=False,
        owned_page=owned_page,
        source="统一专属配置目录",
        endpoint_url=endpoint_url,
    )


async def open_unified_browser_session(
    playwright: Any,
    *,
    profile_dir: Path | str = DEFAULT_BROWSER_PROFILE_DIR,
    proxy_url: str = "",
    executable: str = "",
    start_url: str = "",
    prefer_existing_cdp: bool = True,
    cdp_endpoint_url: str = "",
    cdp_timeout_ms: int = 12_000,
    create_new_tab: bool = True,
    allow_managed_fallback: bool = True,
    reuse_managed_window: bool = True,
) -> ChromeDevToolsBridge:
    """Unified entry point: prefer existing remote-debugging Chrome/Edge, else fall back to unified profile."""
    if prefer_existing_cdp:
        bridge = await attach_existing_cdp_browser(
            playwright,
            explicit_endpoint=cdp_endpoint_url,
            timeout_ms=cdp_timeout_ms,
            create_new_tab=create_new_tab,
            start_url=start_url,
            profile_dir=profile_dir,
        )
        if bridge is not None:
            return bridge

    if not allow_managed_fallback:
        raise RuntimeError("未检测到可复用的已开启远程调试浏览器")

    return await open_system_chrome(
        playwright,
        profile_dir=profile_dir,
        proxy_url=proxy_url,
        executable=executable,
        start_url=start_url,
        reuse_existing=reuse_managed_window,
        create_new_tab=create_new_tab,
    )


class _suppress_all:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> bool:
        return True
