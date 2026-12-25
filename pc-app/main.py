"""Desktop GUI entrypoint for PC Batch ACG Image Tracer (source and windowed .exe)."""

from __future__ import annotations

import ctypes
import os
import sys
import traceback
from pathlib import Path

# Windowed PyInstaller / pythonw builds start without console handles; point None streams to devnull.
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w", encoding="utf-8")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w", encoding="utf-8")

from PySide6.QtCore import QTimer
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from core.config import APP_DIR, RESOURCE_DIR, migrate_legacy_user_data
from ui.main_window import AcgTracerPcWindow


def _configure_windows_taskbar_icon(app: QApplication) -> None:
    if sys.platform == "win32":
        try:
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("AsCrovo.AcgImageTracer.PC")
        except Exception:
            pass

    for candidate in (
        RESOURCE_DIR / "assets" / "app_icon.ico",
        APP_DIR / "assets" / "app_icon.ico",
    ):
        if candidate.is_file():
            app.setWindowIcon(QIcon(str(candidate)))
            break


def _run_smoke_test(app: QApplication) -> int:
    import core.batch_engine  # noqa: F401
    import core.engines.browser_engines  # noqa: F401
    import core.engines.fast_engines  # noqa: F401
    import core.orca_bridge  # noqa: F401

    win = AcgTracerPcWindow(auto_refresh_orca=False, auto_load_latest_history=False)
    assert win.tabs.count() == 4
    assert win.orca_mode_tabs.count() == 2
    win.close()
    app.processEvents()
    return 0


def main() -> int:
    app = QApplication(sys.argv)
    _configure_windows_taskbar_icon(app)

    args = sys.argv[1:]
    try:
        if "--smoke-test" in args:
            return _run_smoke_test(app)

        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            if APP_DIR.resolve() != exe_dir and not (exe_dir.parent.parent / "pc_cli.py").is_file():
                migrate_legacy_user_data(exe_dir, APP_DIR)

        cli_paths = [Path(arg) for arg in args if not arg.startswith("-") and Path(arg).exists()]
        win = AcgTracerPcWindow(auto_load_latest_history=not bool(cli_paths))
        if cli_paths:
            win._set_inputs(cli_paths)
            if "--auto-start" in args:
                QTimer.singleShot(250, win._start_batch)
        win.show()
        return app.exec()
    except Exception:
        err_text = traceback.format_exc()
        try:
            APP_DIR.mkdir(parents=True, exist_ok=True)
            (APP_DIR / "pc_app_error.log").write_text(err_text, encoding="utf-8")
        except Exception:
            pass
        QMessageBox.critical(None, "ACG Image Tracer 启动失败", f"程序启动出现异常：\n\n{err_text[:1200]}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
