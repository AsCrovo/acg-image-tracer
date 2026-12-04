"""Attach Playwright to the user's own Chrome / Edge through the DevTools protocol.

Why this module exists
----------------------
Playwright-managed browsers (bundled Chromium, and ``channel="chrome"`` launches)
expose automation markers such as ``navigator.webdriver = true`` plus a clean,
history-less profile.  ascii2d's Cloudflare gate treats that combination as
non-human, so the interactive check keeps re-arming and the flow never reaches
the result page.

This module takes a different, non-circumventing route: it starts the *real*
browser binary the user already has installed, with its own persistent profile
directory, and simply attaches to it over CDP.  The profile keeps its own
cookies and verification state between runs, and if a challenge does appear the
user completes it themselves in a normal browser window.  We never click,
solve, spoof fingerprints, or replay verification cookies.
"""

from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import APP_DIR

logger = logging.getLogger(__name__)

DEFAULT_CHROME_PROFILE_DIR = APP_DIR / "ascii2d_chrome_profile"
_PORT_FILENAME = "devtools_port.txt"
_STARTUP_TIMEOUT_SEC = 30.0

_WINDOWS_BROWSER_CANDIDATES: tuple[tuple[str, str], ...] = (
    ("chrome", r"Google\Chrome\Application\chrome.exe"),
    ("chrome", r"Google\Chrome Beta\Application\chrome.exe"),
    ("msedge", r"Microsoft\Edge\Application\msedge.exe"),
)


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
    """A live CDP attachment to a real Chrome/Edge window."""

    browser: Any
    context: Any
    page: Any
    port: int
    executable: str
    profile_dir: Path
    process: subprocess.Popen[bytes] | None = None
    started_by_us: bool = False

    def title(self) -> str:
        return Path(self.executable).name or "browser"

    def stop(self) -> None:
        """Close the browser only when this process started it; otherwise just detach."""
        if not self.started_by_us or self.process is None:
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
        "--remote-allow-origins=*",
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
    try:
        first = (profile_dir / "DevToolsActivePort").read_text(encoding="utf-8").splitlines()[0].strip()
        return int(first)
    except (OSError, ValueError, IndexError):
        return 0


def _wait_for_devtools(port: int, process: subprocess.Popen[bytes] | None, timeout: float) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _devtools_version(port) is not None:
            return True
        if process is not None and process.poll() is not None:
            return False
        time.sleep(0.25)
    return False


async def open_system_chrome(
    playwright: Any,
    *,
    profile_dir: Path | str,
    proxy_url: str = "",
    executable: str = "",
    start_url: str = "https://ascii2d.net/",
    reuse_existing: bool = True,
) -> ChromeDevToolsBridge:
    """
    Start (or re-attach to) the user's own Chrome/Edge and return a CDP bridge.

    Raises ``RuntimeError`` with an actionable message when no usable browser is
    available so callers can fall back to the plain drag-and-drop flow.
    """
    profile_path = Path(profile_dir).expanduser().resolve()
    profile_path.mkdir(parents=True, exist_ok=True)

    process: subprocess.Popen[bytes] | None = None
    started_by_us = False
    port = 0

    if reuse_existing:
        saved = _read_port_file(profile_path)
        if saved and _devtools_version(saved) is not None:
            port = saved
            logger.debug("复用已有系统浏览器 CDP 端口 %s", port)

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

    browser = await playwright.chromium.connect_over_cdp(f"http://127.0.0.1:{port}")
    contexts = getattr(browser, "contexts", None) or []
    if contexts:
        context = contexts[0]
    else:  # pragma: no cover - CDP always exposes the default context
        context = await browser.new_context()
    page = None
    for candidate in context.pages:
        if "ascii2d.net" in str(getattr(candidate, "url", "") or ""):
            page = candidate
            break
    if page is None:
        page = context.pages[0] if context.pages else await context.new_page()
    if start_url and "ascii2d.net" not in str(getattr(page, "url", "") or ""):
        try:
            await page.goto(start_url, wait_until="domcontentloaded", timeout=30_000)
        except Exception as exc:
            logger.debug("系统浏览器打开 ascii2d 失败: %s", exc)

    return ChromeDevToolsBridge(
        browser=browser,
        context=context,
        page=page,
        port=port,
        executable=exe_for_report,
        profile_dir=profile_path,
        process=process,
        started_by_us=started_by_us,
    )


class _suppress_all:
    def __enter__(self) -> None:
        return None

    def __exit__(self, *_exc: object) -> bool:
        return True
