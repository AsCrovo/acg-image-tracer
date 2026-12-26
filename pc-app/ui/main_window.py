"""PySide6 native desktop GUI with drag-and-drop batch tracing, review, and Orca Agent dispatch."""

from __future__ import annotations

import asyncio
import html
import json
import os
import re
import subprocess
import threading
import time
from collections import OrderedDict
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from PySide6.QtCore import Qt, QThread, QTimer, QUrl, Signal
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QDragEnterEvent,
    QDropEvent,
    QImageReader,
    QKeySequence,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QSplitter,
    QStyle,
    QStyleOptionButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from ui.flow_layout import FlowLayout, make_flow_row

from core.batch_engine import BatchProgress, BatchSearchRunner
from core.bundle import BundlePaths, generate_handoff_bundle
from core.config import (
    APP_DIR,
    APP_VERSION,
    DEFAULT_CONFIG_PATH,
    PC_CLI_PATH as _CONFIG_PC_CLI_PATH,
    SERVER_CLI_PATH as _CONFIG_SERVER_CLI_PATH,
    PcTracerConfig,
    parse_api_keys,
)
from core.engines.browser_engines import (
    HUMAN_VERIFY_TIMEOUT_SEC,
    PlaywrightFallbackSearcher,
    wait_human_verify_event,
)
from core.engines.chrome_bridge import format_cdp_probe_summary, is_cdp_batch_active
from core.engines.fast_engines import EngineHit, EngineRateLimitedError
from core.filename_parser import enrich_booru_post_url
from core.hd_fetcher import HdDownloadResult, download_hd_image, resolve_hd_image_info
from core.orca_bridge import OrcaBridge, OrcaDispatchResult, OrcaInstalledAgent, OrcaSessionInfo, OrcaWorktreeInfo
from core.organizer import apply_organize_plan
from core.scorer import extract_ids_from_hit, score_image
from core.social_accounts import (
    check_pixiv_follow,
    clear_x_profile_session,
    has_saved_x_profile_session,
    login_via_browser,
    normalize_pixiv_phpsessid,
    resolve_follow_target_from_item,
    resolve_pixiv_author_by_pid,
    set_pixiv_follow,
    verify_pixiv_login,
    x_check_or_toggle_follow,
)
from core.store import PcTracerStore, StoredBatchItem, export_history_items_to_file
from core.url_fetcher import download_image_from_url, is_image_url
from core.win_integration import install_context_menu, is_context_menu_installed, uninstall_context_menu
from presets.agent_presets import list_all_presets, render_prompt_template

PC_CLI_PATH = str(_CONFIG_PC_CLI_PATH)
SERVER_CLI_PATH = str(_CONFIG_SERVER_CLI_PATH)

SAUCENAO_ACCOUNT_URL = "https://saucenao.com/user.php"
SAUCENAO_API_PAGE_URL = "https://saucenao.com/user.php?page=search-api"

TIER_DISPLAY_MAP: dict[str, tuple[str, str, str, str, str]] = {
    # tier: (label, dark_fg, dark_bg, light_fg, light_bg)
    "MATCHED": ("🟢 已确定", "#86EFAC", "#173326", "#166534", "#DCFCE7"),
    "AMBIGUOUS": ("🟡 疑似", "#FCD34D", "#3A2B14", "#92400E", "#FEF3C7"),
    "AI_LOCAL": ("🤖 本地AI", "#D8B4FE", "#2E1C44", "#6B21A8", "#F3E8FF"),
    "UNMATCHED": ("🔴 未找到", "#FCA5A5", "#3C1B1E", "#991B1B", "#FEE2E2"),
    "PENDING": ("⏳ 待查", "#9AA4C4", "#222738", "#475569", "#E2E8F0"),
}


def _safe_html_text(val: Any) -> str:
    return html.escape(str(val or ""), quote=True)


def _safe_http_url(raw: Any) -> str:
    url = str(raw or "").strip()
    if not url:
        return ""
    parsed = urlparse(url)
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return ""
    return html.escape(url, quote=True)

DARK_STYLE = """
QMainWindow, QWidget {
    background-color: #151822;
    color: #ECEEF6;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QGroupBox {
    border: 1px solid #2A3044;
    border-radius: 10px;
    margin-top: 10px;
    padding: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #9FB0FF;
}
QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox, QTableWidget {
    background-color: #1D2230;
    border: 1px solid #303750;
    border-radius: 8px;
    padding: 5px 8px;
    color: #ECEEF6;
    selection-background-color: #4658B8;
}
QPushButton {
    background-color: #272E42;
    border: 1px solid #38425E;
    border-radius: 8px;
    padding: 6px 14px;
    color: #ECEEF6;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #323B54;
}
QPushButton:checked {
    background-color: #4658B8;
    border-color: #5B6EE1;
    color: #FFFFFF;
}
QPushButton:disabled {
    background-color: #1A1F2C;
    border-color: #282F42;
    color: #5D6682;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background-color: #171B26;
    border-color: #252B3D;
    color: #66708F;
}
QToolTip {
    background-color: #242A3B;
    color: #ECEEF6;
    border: 1px solid #465275;
    padding: 5px 8px;
    border-radius: 6px;
}
QPushButton[followState="following"] {
    background-color: #1F4E3A;
    border-color: #368E64;
    color: #A7F3D0;
}
QPushButton[followState="not_following"] {
    background-color: #4658B8;
    border-color: #6C7BFF;
    color: #FFFFFF;
}
QPushButton[followState="error"] {
    background-color: #4B2326;
    border-color: #B4535A;
    color: #FECACA;
}
QTableWidget {
    alternate-background-color: #191E2B;
}
QPushButton#primaryBtn {
    background-color: #4658B8;
    border-color: #5B6EE1;
    color: #FFFFFF;
}
QPushButton#primaryBtn:hover {
    background-color: #5568CF;
}
QPushButton#accentBtn {
    background-color: #2A6F4E;
    border-color: #368E64;
    color: #FFFFFF;
}
QTabWidget::pane {
    border: 1px solid #2A3044;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background: #1B202E;
    border: 1px solid #2A3044;
    padding: 8px 16px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
}
QTabBar::tab:selected {
    background: #4658B8;
    color: #FFFFFF;
}
QTabWidget#subTabs::pane {
    border: 1px solid #2A3044;
    border-radius: 8px;
    top: -1px;
    padding: 6px;
}
QTabWidget#subTabs QTabBar::tab {
    background: #1B202E;
    border: 1px solid #2A3044;
    padding: 6px 12px;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-right: 4px;
    color: #B4BCD6;
}
QTabWidget#subTabs QTabBar::tab:selected {
    background: #4658B8;
    border-color: #5B6EE1;
    color: #FFFFFF;
}
QLabel {
    background-color: transparent;
}
QCheckBox, QRadioButton {
    spacing: 8px;
    background-color: transparent;
    color: #ECEEF6;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 2px solid #7C89B0;
    background-color: #1D2230;
}
QCheckBox::indicator {
    border-radius: 4px;
}
QRadioButton::indicator {
    border-radius: 10px;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: #B3C1FF;
}
QCheckBox::indicator:checked {
    background-color: #5B6EE1;
    border-color: #9FB0FF;
}
QRadioButton::indicator:checked {
    border-color: #9FB0FF;
    background-color: qradialgradient(
        cx:0.5, cy:0.5, radius:0.48, fx:0.5, fy:0.5,
        stop:0 #FFFFFF, stop:0.42 #9FB0FF, stop:0.48 #1D2230, stop:1 #1D2230
    );
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {
    border-color: #414A68;
    background-color: #171B26;
}
QHeaderView::section {
    background-color: #222838;
    color: #C4C9DF;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #303750;
}
QProgressBar {
    border: 1px solid #303750;
    border-radius: 8px;
    background-color: #1D2230;
    text-align: center;
    height: 20px;
}
QProgressBar::chunk {
    background-color: #4658B8;
    border-radius: 7px;
}
QFrame#quotaAlertBanner {
    background-color: #3A2218;
    border: 1px solid #E07A3F;
    border-radius: 10px;
    padding: 4px;
}
QLabel#quotaAlertLabel {
    color: #FFD7B5;
    font-weight: 600;
}
QFrame#humanVerifyBanner {
    background-color: #1D2542;
    border: 1px solid #6C7BFF;
    border-radius: 10px;
    padding: 4px;
}
QFrame#keyGuideCard {
    background-color: #1B2233;
    border: 1px solid #3B4A75;
    border-radius: 8px;
    padding: 4px;
}
QLabel#humanVerifyLabel {
    color: #DCE3FF;
    font-weight: 600;
}
QStatusBar {
    background-color: #151924;
    border-top: 1px solid #2A3044;
    padding: 2px 10px;
}
QLabel#noticeLabel {
    color: #B9C7F0;
    font-size: 12px;
}
QLabel#mutedLabel {
    color: #9AA4C4;
    font-size: 12px;
}
QLabel#previewLabel {
    background-color: #10131B;
    border-radius: 10px;
    border: 1px solid #2A3044;
    color: #9AA4C4;
}
QScrollBar:horizontal {
    height: 12px;
    background: #141822;
    border-top: 1px solid #2A3044;
}
QScrollBar::handle:horizontal {
    background: #465070;
    min-width: 36px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:horizontal:hover {
    background: #5B6EE1;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar:vertical {
    width: 12px;
    background: #141822;
    border-left: 1px solid #2A3044;
}
QScrollBar::handle:vertical {
    background: #465070;
    min-height: 36px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:vertical:hover {
    background: #5B6EE1;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""

LIGHT_STYLE = """
QMainWindow, QWidget {
    background-color: #F5F7FC;
    color: #1A1D29;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
    font-size: 13px;
}
QGroupBox {
    border: 1px solid #D5DCEB;
    border-radius: 10px;
    margin-top: 10px;
    padding: 12px;
    font-weight: 600;
}
QGroupBox::title {
    subcontrol-origin: margin;
    left: 12px;
    padding: 0 6px;
    color: #3447A6;
}
QLineEdit, QPlainTextEdit, QTextBrowser, QComboBox, QSpinBox, QTableWidget {
    background-color: #FFFFFF;
    border: 1px solid #CBD3E4;
    border-radius: 8px;
    padding: 5px 8px;
    color: #1A1D29;
    selection-background-color: #4355B9;
    selection-color: #FFFFFF;
}
QPushButton {
    background-color: #FFFFFF;
    border: 1px solid #C5CFE3;
    border-radius: 8px;
    padding: 6px 14px;
    color: #1A1D29;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #EBF0FB;
}
QPushButton:checked {
    background-color: #4355B9;
    border-color: #2E3D96;
    color: #FFFFFF;
}
QPushButton:disabled {
    background-color: #ECEFF6;
    border-color: #D9DFEB;
    color: #95A0B8;
}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {
    background-color: #EEF1F8;
    border-color: #DCE2EE;
    color: #8A94AC;
}
QToolTip {
    background-color: #FFFFFF;
    color: #1A1D29;
    border: 1px solid #C5CFE3;
    padding: 5px 8px;
    border-radius: 6px;
}
QPushButton[followState="following"] {
    background-color: #DCFCE7;
    border-color: #86EFAC;
    color: #166534;
}
QPushButton[followState="not_following"] {
    background-color: #4355B9;
    border-color: #3243A3;
    color: #FFFFFF;
}
QPushButton[followState="error"] {
    background-color: #FEE2E2;
    border-color: #FCA5A5;
    color: #991B1B;
}
QTableWidget {
    alternate-background-color: #F3F6FC;
}
QPushButton#primaryBtn {
    background-color: #4355B9;
    border-color: #3243A3;
    color: #FFFFFF;
}
QPushButton#primaryBtn:hover {
    background-color: #3446AA;
}
QPushButton#accentBtn {
    background-color: #247A52;
    border-color: #1B6341;
    color: #FFFFFF;
}
QTabWidget::pane {
    border: 1px solid #D5DCEB;
    border-radius: 10px;
    top: -1px;
}
QTabBar::tab {
    background: #E8ECF6;
    border: 1px solid #D5DCEB;
    padding: 8px 16px;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
    margin-right: 4px;
    color: #3E4863;
}
QTabBar::tab:selected {
    background: #4355B9;
    border-color: #3243A3;
    color: #FFFFFF;
}
QTabWidget#subTabs::pane {
    border: 1px solid #D5DCEB;
    border-radius: 8px;
    top: -1px;
    padding: 6px;
}
QTabWidget#subTabs QTabBar::tab {
    background: #E8ECF6;
    border: 1px solid #D5DCEB;
    padding: 6px 12px;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
    margin-right: 4px;
    color: #4A546E;
}
QTabWidget#subTabs QTabBar::tab:selected {
    background: #4355B9;
    border-color: #3243A3;
    color: #FFFFFF;
}
QLabel {
    background-color: transparent;
    color: #1A1D29;
}
QCheckBox, QRadioButton {
    spacing: 8px;
    background-color: transparent;
    color: #1A1D29;
}
QCheckBox::indicator, QRadioButton::indicator {
    width: 16px;
    height: 16px;
    border: 2px solid #7280A3;
    background-color: #FFFFFF;
}
QCheckBox::indicator {
    border-radius: 4px;
}
QRadioButton::indicator {
    border-radius: 10px;
}
QCheckBox::indicator:hover, QRadioButton::indicator:hover {
    border-color: #4355B9;
}
QCheckBox::indicator:checked {
    background-color: #4355B9;
    border-color: #2E3D96;
}
QRadioButton::indicator:checked {
    border-color: #4355B9;
    background-color: qradialgradient(
        cx:0.5, cy:0.5, radius:0.48, fx:0.5, fy:0.5,
        stop:0 #FFFFFF, stop:0.42 #4355B9, stop:0.48 #FFFFFF, stop:1 #FFFFFF
    );
}
QCheckBox::indicator:disabled, QRadioButton::indicator:disabled {
    border-color: #C7CFDF;
    background-color: #EEF1F8;
}
QHeaderView::section {
    background-color: #E9EEF8;
    color: #2D364C;
    padding: 6px;
    border: none;
    border-bottom: 1px solid #CBD3E4;
}
QProgressBar {
    border: 1px solid #CBD3E4;
    border-radius: 8px;
    background-color: #E8ECF6;
    color: #1A1D29;
    text-align: center;
    height: 20px;
}
QProgressBar::chunk {
    background-color: #4355B9;
    border-radius: 7px;
}
QFrame#quotaAlertBanner {
    background-color: #FFF3E6;
    border: 1px solid #E07A3F;
    border-radius: 10px;
    padding: 4px;
}
QLabel#quotaAlertLabel {
    color: #8A3B12;
    font-weight: 600;
}
QFrame#humanVerifyBanner {
    background-color: #EAF0FF;
    border: 1px solid #4355B9;
    border-radius: 10px;
    padding: 4px;
}
QFrame#keyGuideCard {
    background-color: #F1F4FB;
    border: 1px solid #CBD3E4;
    border-radius: 8px;
    padding: 4px;
}
QLabel#humanVerifyLabel {
    color: #1F2F70;
    font-weight: 600;
}
QStatusBar {
    background-color: #ECEFF7;
    border-top: 1px solid #CBD3E4;
    padding: 2px 10px;
}
QLabel#noticeLabel {
    color: #2E418A;
    font-size: 12px;
}
QLabel#mutedLabel {
    color: #5A6480;
    font-size: 12px;
}
QLabel#previewLabel {
    background-color: #EBEEF6;
    border-radius: 10px;
    border: 1px solid #CBD3E4;
    color: #5A6480;
}
QScrollBar:horizontal {
    height: 12px;
    background: #EAEEF7;
    border-top: 1px solid #D5DCEB;
}
QScrollBar::handle:horizontal {
    background: #B8C2D9;
    min-width: 36px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:horizontal:hover {
    background: #4355B9;
}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {
    width: 0px;
}
QScrollBar:vertical {
    width: 12px;
    background: #EAEEF7;
    border-left: 1px solid #D5DCEB;
}
QScrollBar::handle:vertical {
    background: #B8C2D9;
    min-height: 36px;
    border-radius: 5px;
    margin: 2px;
}
QScrollBar::handle:vertical:hover {
    background: #4355B9;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""


class _ContrastCheckBox(QCheckBox):
    """Dark-theme QCheckBox that draws a high-contrast white checkmark inside its QSS box."""

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.isChecked():
            return
        opt = QStyleOptionButton()
        self.initStyleOption(opt)
        rect = self.style().subElementRect(QStyle.SubElement.SE_CheckBoxIndicator, opt, self)
        if not rect.isValid():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        check_color = (
            QColor("#FFFFFF")
            if self.isEnabled()
            else (QColor("#8F9AB3") if self.palette().window().color().lightness() > 128 else QColor("#6D7796"))
        )
        pen = QPen(
            check_color,
            2.2,
            Qt.PenStyle.SolidLine,
            Qt.PenCapStyle.RoundCap,
            Qt.PenJoinStyle.RoundJoin,
        )
        painter.setPen(pen)
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        path = QPainterPath()
        path.moveTo(x + w * 0.24, y + h * 0.52)
        path.lineTo(x + w * 0.43, y + h * 0.72)
        path.lineTo(x + w * 0.76, y + h * 0.30)
        painter.drawPath(path)
        painter.end()


class BatchWorkerThread(QThread):
    progress_signal = Signal(object)
    human_verify_signal = Signal(str, str)
    human_verify_resolved_signal = Signal(str)
    finished_signal = Signal(str, list, object)
    error_signal = Signal(str)

    def __init__(
        self,
        config: PcTracerConfig,
        inputs: list[Path],
        output_dir: Path,
        resume_run_id: str | None = None,
        rerun_unresolved_only: bool = False,
    ) -> None:
        super().__init__()
        self.config = config
        self.inputs = inputs
        self.output_dir = output_dir
        self.resume_run_id = resume_run_id
        self.rerun_unresolved_only = rerun_unresolved_only
        self._runner: BatchSearchRunner | None = None
        self._verify_event = threading.Event()
        self._verify_continue = False
        self._cancelled = False

    def resolve_human_verify(self, should_continue: bool) -> None:
        self._verify_continue = bool(should_continue)
        self._verify_event.set()

    def request_pause(self) -> None:
        self._cancelled = True
        if self._runner is not None:
            self._runner.request_pause()
        self.resolve_human_verify(False)

    def set_saucenao_paused(self, paused: bool) -> None:
        if self._runner is not None:
            self._runner.set_engine_suspended("saucenao", paused)

    def run(self) -> None:
        store = PcTracerStore(self.config.db_path)
        self._runner = BatchSearchRunner(self.config, store)

        async def _await_human_verify(site_name: str, message: str) -> bool:
            if self._cancelled:
                return False
            self._verify_continue = False
            self._verify_event.clear()
            self.human_verify_signal.emit(site_name, message)
            signalled = await wait_human_verify_event(
                self._verify_event,
                is_cancelled=lambda: self._cancelled,
                timeout_sec=HUMAN_VERIFY_TIMEOUT_SEC,
            )
            return signalled and self._verify_continue and not self._cancelled

        try:
            run_id, items = asyncio.run(
                self._runner.run(
                    self.inputs,
                    self.output_dir,
                    on_progress=lambda p: self.progress_signal.emit(p),
                    resume_run_id=self.resume_run_id,
                    on_human_verify=_await_human_verify,
                    rerun_unresolved_only=self.rerun_unresolved_only,
                    on_human_verify_resolved=lambda site: self.human_verify_resolved_signal.emit(site),
                )
            )
            bundle = generate_handoff_bundle(run_id, items, self.output_dir)
            self.finished_signal.emit(run_id, items, bundle)
        except Exception as exc:
            self.error_signal.emit(str(exc))
        finally:
            self._runner = None
            store.close()


class SingleAscii2dThread(QThread):
    human_verify_signal = Signal(str, str)
    human_verify_resolved_signal = Signal(str)
    done_signal = Signal(str, list, str)

    def __init__(
        self,
        *,
        file_path: str,
        dhash_hex: str,
        proxy_url: str,
        enrich_metadata: bool,
        pixiv_phpsessid: str,
        max_hamming: int,
        use_system_chrome: bool = True,
        browser_executable: str = "",
        profile_dir: Path | str | None = None,
        prefer_existing_cdp: bool = True,
        cdp_endpoint_url: str = "",
        human_verify_timeout_sec: float = HUMAN_VERIFY_TIMEOUT_SEC,
    ) -> None:
        super().__init__()
        self._file_path = file_path
        self._dhash_hex = dhash_hex
        self._proxy_url = proxy_url
        self._enrich_metadata = enrich_metadata
        self._pixiv_phpsessid = pixiv_phpsessid
        self._max_hamming = max_hamming
        self._use_system_chrome = use_system_chrome
        self._browser_executable = browser_executable
        self._profile_dir = profile_dir
        self._prefer_existing_cdp = prefer_existing_cdp
        self._cdp_endpoint_url = cdp_endpoint_url
        self._human_verify_timeout_sec = float(human_verify_timeout_sec)
        self._verify_event = threading.Event()
        self._verify_continue = False
        self._cancelled = False

    def resolve_human_verify(self, should_continue: bool) -> None:
        self._verify_continue = bool(should_continue)
        self._verify_event.set()

    def request_cancel(self) -> None:
        self._cancelled = True
        self.resolve_human_verify(False)

    def run(self) -> None:
        emitted = False

        def _emit_once(hits: list[dict[str, Any]], err: str) -> None:
            nonlocal emitted
            if not emitted:
                emitted = True
                self.done_signal.emit(self._file_path, hits, err)

        async def _await_verify(site_name: str, message: str) -> bool:
            if self._cancelled:
                return False
            self._verify_continue = False
            self._verify_event.clear()
            self.human_verify_signal.emit(site_name, message)
            signalled = await wait_human_verify_event(
                self._verify_event,
                is_cancelled=lambda: self._cancelled,
                timeout_sec=self._human_verify_timeout_sec,
            )
            return signalled and self._verify_continue and not self._cancelled

        async def _work() -> list[dict[str, Any]]:
            if self._cancelled:
                return []
            dhash_int = int(self._dhash_hex, 16) if self._dhash_hex else 0
            async with PlaywrightFallbackSearcher(
                proxy_url=self._proxy_url,
                headless=False,
                on_human_verify=_await_verify,
                launch_main_browser=False,
                on_human_verify_resolved=lambda site: self.human_verify_resolved_signal.emit(site),
                use_system_chrome=self._use_system_chrome,
                browser_executable=self._browser_executable,
                profile_dir=self._profile_dir,
                prefer_existing_cdp=self._prefer_existing_cdp,
                cdp_endpoint_url=self._cdp_endpoint_url,
                human_verify_timeout_sec=self._human_verify_timeout_sec,
            ) as searcher:
                hits = await searcher.search_ascii2d(
                    Path(self._file_path),
                    orig_dhash=dhash_int,
                    max_hamming=self._max_hamming,
                )
            if self._cancelled:
                return []
            if hits and self._enrich_metadata:
                enriched: list[EngineHit] = []
                for h in hits:
                    cur = h
                    cand_url = cur.source_url or cur.post_url
                    if re.search(
                        r"https?://(?:"
                        r"(?:danbooru|safebooru)\.donmai\.us/posts/\d+"
                        r"|(?:www\.)?gelbooru\.com/\S*\bid=\d+"
                        r"|yande\.re/post/show/\d+"
                        r"|konachan\.(?:com|net)/post/show/\d+"
                        r")",
                        cand_url or "",
                        re.IGNORECASE,
                    ):
                        info = await enrich_booru_post_url(cand_url, proxy_url=self._proxy_url)
                        if info:
                            new_extra = dict(cur.extra or {})
                            orig_url = info.get("original_source_url") or ""
                            if orig_url:
                                new_extra["original_source_url"] = orig_url
                                new_extra["original_platform"] = info.get("original_platform") or ""
                                new_extra["danbooru_post_url"] = info.get("post_url") or cand_url
                            if info.get("pid"):
                                new_extra["pid"] = info["pid"]
                            if info.get("author_id"):
                                new_extra["author_id"] = info["author_id"]
                            cur = EngineHit(
                                engine=cur.engine,
                                title=cur.title,
                                artist=cur.artist or info.get("artist") or "",
                                work=cur.work or info.get("work") or "",
                                character=cur.character or info.get("character") or "",
                                similarity=cur.similarity,
                                source_url=orig_url or cur.source_url,
                                post_url=info.get("post_url") or cur.post_url,
                                preview_url=cur.preview_url,
                                extra=new_extra,
                            )
                    hp, ha = extract_ids_from_hit(cur)
                    if (
                        hp
                        and "pixiv.net" in (cur.source_url or cur.post_url or "").lower()
                        and (not cur.artist.strip() or not ha)
                    ):
                        uid, uname = await resolve_pixiv_author_by_pid(
                            hp,
                            phpsessid=self._pixiv_phpsessid,
                            proxy_url=self._proxy_url,
                        )
                        if uid or uname:
                            new_extra = dict(cur.extra or {})
                            if uid and not new_extra.get("author_id"):
                                new_extra["author_id"] = uid
                                new_extra.setdefault("author_url", f"https://www.pixiv.net/users/{uid}")
                            cur = EngineHit(
                                engine=cur.engine,
                                title=cur.title,
                                artist=cur.artist or uname,
                                work=cur.work,
                                character=cur.character,
                                similarity=cur.similarity,
                                source_url=cur.source_url,
                                post_url=cur.post_url,
                                preview_url=cur.preview_url,
                                extra=new_extra,
                            )
                    enriched.append(cur)
                hits = enriched
            return [h.to_dict() for h in hits]

        try:
            res = asyncio.run(_work())
            if self._cancelled:
                _emit_once([], "已取消 Ascii2d 搜图")
            else:
                _emit_once(res, "")
        except EngineRateLimitedError as exc:
            _emit_once([], str(exc))
        except asyncio.CancelledError:
            _emit_once([], "Ascii2d 搜图已取消")
        except Exception as exc:
            _emit_once([], str(exc))
        finally:
            if not emitted:
                _emit_once([], "Ascii2d 搜图异常中断")


class OrcaRefreshThread(QThread):
    loaded_signal = Signal(bool, str, list, list, list)

    def __init__(self, bridge: OrcaBridge) -> None:
        super().__init__()
        self.bridge = bridge

    def run(self) -> None:
        running, msg = self.bridge.check_status()
        agents = self.bridge.list_installed_agents() if running else []
        worktrees = self.bridge.list_worktrees() if running else []
        sessions = self.bridge.list_running_agents() if running else []
        self.loaded_signal.emit(running, msg, agents, worktrees, sessions)


class OrcaDispatchThread(QThread):
    done_signal = Signal(object)

    def __init__(self, fn) -> None:
        super().__init__()
        self._fn = fn

    def run(self) -> None:
        try:
            res = self._fn()
            self.done_signal.emit(res)
        except Exception as exc:
            self.done_signal.emit(OrcaDispatchResult(ok=False, mode="launch", detail=str(exc)))


class OrcaReadThread(QThread):
    done_signal = Signal(bool, dict, str)

    def __init__(self, bridge: OrcaBridge, target: str) -> None:
        super().__init__()
        self._bridge = bridge
        self._target = target

    def run(self) -> None:
        try:
            ok, data, err = self._bridge.read_session(self._target)
            self.done_signal.emit(bool(ok), data if isinstance(data, dict) else {}, str(err or ""))
        except Exception as exc:
            self.done_signal.emit(False, {}, str(exc))


class UrlDownloadThread(QThread):
    done_signal = Signal(str, str, str)  # (url, saved_path, error_msg)

    def __init__(self, url: str, cache_dir: Path, proxy_url: str, auto_start: bool = True) -> None:
        super().__init__()
        self._url = url
        self._cache_dir = cache_dir
        self._proxy_url = proxy_url
        self.auto_start = auto_start

    def run(self) -> None:
        try:
            saved = asyncio.run(
                download_image_from_url(
                    self._url,
                    self._cache_dir,
                    proxy_url=self._proxy_url,
                )
            )
            self.done_signal.emit(self._url, str(saved), "")
        except Exception as exc:
            self.done_signal.emit(self._url, "", str(exc))


class HdDownloadThread(QThread):
    done_signal = Signal(object)

    def __init__(
        self,
        *,
        source_urls: list[tuple[str, str]],
        md5: str,
        pid: str,
        page_index: int | None,
        local_path: Path,
        dest_dir: Path,
        proxy_url: str,
        replace_original: bool,
        pixiv_phpsessid: str = "",
    ) -> None:
        super().__init__()
        self._source_urls = source_urls
        self._md5 = md5
        self._pid = pid
        self._page_index = page_index
        self._local_path = local_path
        self._dest_dir = dest_dir
        self._proxy_url = proxy_url
        self._replace_original = replace_original
        self._pixiv_phpsessid = pixiv_phpsessid

    def run(self) -> None:
        async def _work() -> HdDownloadResult:
            candidate = None
            for src_url, post_url in self._source_urls:
                candidate = await resolve_hd_image_info(
                    source_url=src_url,
                    post_url=post_url,
                    md5=self._md5,
                    pid=self._pid,
                    page_index=self._page_index,
                    proxy_url=self._proxy_url,
                    pixiv_phpsessid=self._pixiv_phpsessid,
                )
                if candidate is not None:
                    break
            if candidate is None:
                return HdDownloadResult(
                    ok=False,
                    message="当前条目的出处链接暂不支持自动提取高清原图（仅支持 Pixiv / Danbooru / Safebooru / Yande.re / Konachan / Gelbooru）。",
                )
            return await download_hd_image(
                candidate=candidate,
                local_path=self._local_path,
                dest_dir=self._dest_dir,
                proxy_url=self._proxy_url,
                replace_original=self._replace_original,
            )

        try:
            res = asyncio.run(_work())
            self.done_signal.emit(res)
        except Exception as exc:
            self.done_signal.emit(HdDownloadResult(ok=False, message=f"原图下载异常: {exc}"))


class SocialActionThread(QThread):
    done_signal = Signal(str, dict)

    def __init__(
        self,
        *,
        action: str,
        target: dict[str, str],
        pixiv_phpsessid: str,
        proxy_url: str,
        prefer_existing_cdp: bool = True,
        cdp_endpoint_url: str = "",
        browser_executable: str = "",
        profile_dir: Path | str | None = None,
    ) -> None:
        super().__init__()
        self._action = action
        self._target = dict(target)
        self._phpsessid = pixiv_phpsessid
        self._proxy_url = proxy_url
        self._prefer_existing_cdp = prefer_existing_cdp
        self._cdp_endpoint_url = cdp_endpoint_url
        self._browser_executable = browser_executable
        self._profile_dir = profile_dir

    def run(self) -> None:
        cache_key = str(self._target.get("cache_key") or "")
        plat = str(self._target.get("platform") or "")

        async def _work() -> dict[str, Any]:
            if plat == "pixiv":
                if self._action == "verify":
                    info = await verify_pixiv_login(self._phpsessid, proxy_url=self._proxy_url)
                    return {"action": "verify", "ok": True, **info}
                uid = str(self._target.get("account_id") or "").strip()
                fallback_pid = str(self._target.get("fallback_pid") or "").strip()
                if not uid and fallback_pid:
                    uid, _ = await resolve_pixiv_author_by_pid(
                        fallback_pid,
                        phpsessid=self._phpsessid,
                        proxy_url=self._proxy_url,
                    )
                if not uid:
                    return {"state": "error", "detail": "未能解析 Pixiv 作者 ID"}
                if self._action == "check":
                    res = await check_pixiv_follow(uid, self._phpsessid, proxy_url=self._proxy_url)
                    return {
                        "state": "following" if res.get("is_followed") else "not_following",
                        "account_id": uid,
                        "display_name": res.get("user_name") or "",
                        "resolved_uid_key": f"pixiv:{uid}",
                    }
                follow = self._action == "follow"
                await set_pixiv_follow(uid, follow, self._phpsessid, proxy_url=self._proxy_url)
                return {
                    "state": "following" if follow else "not_following",
                    "account_id": uid,
                    "resolved_uid_key": f"pixiv:{uid}",
                }

            handle = str(self._target.get("account_id") or "").strip()
            res = await x_check_or_toggle_follow(
                handle,
                action=self._action,
                proxy_url=self._proxy_url,
                headless=True,
                prefer_existing_cdp=self._prefer_existing_cdp,
                cdp_endpoint_url=self._cdp_endpoint_url,
                browser_executable=self._browser_executable,
                profile_dir=self._profile_dir,
            )
            return {**res, "account_id": handle}

        try:
            payload = asyncio.run(_work())
            self.done_signal.emit(cache_key, payload)
        except Exception as exc:
            self.done_signal.emit(cache_key, {"state": "error", "action": self._action, "detail": str(exc)})


class SocialBrowserLoginThread(QThread):
    done_signal = Signal(dict)

    def __init__(
        self,
        *,
        platform: str,
        proxy_url: str,
        wait_event: threading.Event,
        cancel_event: threading.Event,
        prefer_existing_cdp: bool = True,
        cdp_endpoint_url: str = "",
        browser_executable: str = "",
        profile_dir: Path | str | None = None,
        use_system_chrome: bool = True,
    ) -> None:
        super().__init__()
        self._platform = platform
        self._proxy_url = proxy_url
        self._wait_event = wait_event
        self._cancel_event = cancel_event
        self._prefer_existing_cdp = prefer_existing_cdp
        self._cdp_endpoint_url = cdp_endpoint_url
        self._browser_executable = browser_executable
        self._profile_dir = profile_dir
        self._use_system_chrome = use_system_chrome

    def run(self) -> None:
        try:
            res = asyncio.run(
                login_via_browser(
                    self._platform,
                    self._proxy_url,
                    self._wait_event,
                    self._cancel_event,
                    prefer_existing_cdp=self._prefer_existing_cdp,
                    cdp_endpoint_url=self._cdp_endpoint_url,
                    browser_executable=self._browser_executable,
                    profile_dir=self._profile_dir,
                    use_system_chrome=self._use_system_chrome,
                )
            )
            self.done_signal.emit(res)
        except Exception as exc:
            self.done_signal.emit({"ok": False, "platform": self._platform, "error": str(exc)})


class AcgTracerPcWindow(QMainWindow):
    """Main PySide6 desktop window for batch anime image tracing & Orca agent coordination."""

    def __init__(
        self,
        config: PcTracerConfig | None = None,
        auto_refresh_orca: bool = True,
        auto_load_latest_history: bool = True,
        config_path: Path | None = None,
    ) -> None:
        super().__init__()
        self._config_path: Path | None = (
            config_path
            if config_path is not None
            else (DEFAULT_CONFIG_PATH if config is None else None)
        )
        self.config = config or PcTracerConfig.load()
        self.bridge = OrcaBridge(self.config.resolved_orca_command())
        self._theme_mode: str = "light" if str(self.config.theme_mode).lower() == "light" else "dark"
        self._last_notice_msg: str = "💬 就绪 · 操作消息与引擎提醒将显示在此处，不会覆盖上方进度"
        self._last_notice_level: str = "info"

        self.input_paths: list[Path] = []
        self.current_run_id: str = ""
        self.current_items: list[StoredBatchItem] = []
        self._items_by_path: dict[str, StoredBatchItem] = {}
        self._history_runs_cache: list[dict[str, Any]] = []
        self._history_items_cache: list[StoredBatchItem] = []
        self.current_bundle: BundlePaths | None = None
        self.current_filter: str = "ALL"
        self.sort_column: int = -1
        self.sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder
        self.last_session_handle: str = ""
        self._saucenao_exhausted_in_run: bool = False
        self._saucenao_manual_paused: bool = False
        self._alert_dismissed_state: str = ""

        self._batch_worker: BatchWorkerThread | None = None
        self._orca_refresh_worker: OrcaRefreshThread | None = None
        self._orca_dispatch_worker: OrcaDispatchThread | None = None
        self._orca_read_worker: OrcaReadThread | None = None
        self._url_worker: UrlDownloadThread | None = None
        self._hd_worker: HdDownloadThread | None = None
        self._preview_cache: OrderedDict[tuple[str, int, int, int], QPixmap] = OrderedDict()
        self._preview_source_path: str = ""
        self._single_ascii2d_worker: SingleAscii2dThread | None = None
        self._active_ascii2d_threads: set[SingleAscii2dThread] = set()
        self._single_ascii2d_pending_path: str = ""
        self._social_action_worker: SocialActionThread | None = None
        self._social_login_worker: SocialBrowserLoginThread | None = None
        self._social_login_wait_event: threading.Event | None = None
        self._social_login_cancel_event: threading.Event | None = None
        self._social_login_platform: str = ""
        self._social_follow_cache: dict[str, dict[str, Any]] = {}
        self._sel_follow_target: dict[str, str] | None = None
        self._sel_pid: str = ""
        self._sel_author_id: str = ""
        self._sel_username: str = ""
        self._sel_origin_url: str = ""
        self._live_refresh_timer = QTimer(self)
        self._live_refresh_timer.setSingleShot(True)
        self._live_refresh_timer.setInterval(150)
        self._live_refresh_timer.timeout.connect(self._reload_table)
        self._preview_resize_timer = QTimer(self)
        self._preview_resize_timer.setSingleShot(True)
        self._preview_resize_timer.setInterval(100)
        self._preview_resize_timer.timeout.connect(self._refresh_current_preview)

        self.setWindowTitle(f"ACG Image Tracer PC v{APP_VERSION} — 批量二次元图片溯源与 Orca Agent 协同")
        self.resize(1240, 820)
        self.setAcceptDrops(True)

        self._build_ui()
        self._apply_theme(self._theme_mode, persist=False)
        paste_shortcut = QShortcut(QKeySequence.StandardKey.Paste, self)
        paste_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        paste_shortcut.activated.connect(self._on_paste_shortcut)
        open_shortcut = QShortcut(QKeySequence.StandardKey.Open, self)
        open_shortcut.setContext(Qt.ShortcutContext.WindowShortcut)
        open_shortcut.activated.connect(self._pick_folder)
        mark_matched_sc = QShortcut(QKeySequence("M"), self)
        mark_matched_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        mark_matched_sc.activated.connect(lambda: self._override_shortcut_tier("MATCHED"))
        mark_unmatched_sc = QShortcut(QKeySequence("U"), self)
        mark_unmatched_sc.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        mark_unmatched_sc.activated.connect(lambda: self._override_shortcut_tier("UNMATCHED"))
        self._refresh_preset_combo()
        self._refresh_history_runs()
        if auto_load_latest_history:
            first_done = next(
                (r for r in self._history_runs_cache if int(r.get("done_count") or 0) > 0),
                None,
            )
            if first_done is not None:
                self._load_history_run(
                    str(first_done["run_id"]),
                    switch_to_results=False,
                    select_first=False,
                )
        if auto_refresh_orca:
            self._refresh_orca_environment()

    def closeEvent(self, event) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.request_pause()
        if self._single_ascii2d_worker is not None and self._single_ascii2d_worker.isRunning():
            self._single_ascii2d_worker.request_cancel()
        if self._social_login_cancel_event is not None:
            self._social_login_cancel_event.set()
        for w in (
            self._batch_worker,
            self._single_ascii2d_worker,
            *self._active_ascii2d_threads,
            self._orca_refresh_worker,
            self._orca_dispatch_worker,
            self._orca_read_worker,
            self._url_worker,
            self._hd_worker,
            self._social_action_worker,
            self._social_login_worker,
        ):
            if w is not None and w.isRunning():
                if isinstance(w, SingleAscii2dThread):
                    w.request_cancel()
                w.wait(2000)
        super().closeEvent(event)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if hasattr(self, "_preview_resize_timer") and self._preview_source_path:
            self._preview_resize_timer.start()

    def _persist_config(self) -> None:
        target = self._config_path or DEFAULT_CONFIG_PATH
        self.config.save(target)

    def _override_shortcut_tier(self, new_tier: str) -> None:
        fw = QApplication.focusWidget()
        if isinstance(fw, (QLineEdit, QPlainTextEdit)):
            return
        if self.tabs.currentIndex() == 0 and self._selected_item() is not None:
            self._override_selected_tier(new_tier)

    def _style_tier_cell(self, cell: QTableWidgetItem, tier_key: str) -> None:
        norm = str(tier_key or "UNMATCHED").upper()
        info = TIER_DISPLAY_MAP.get(norm, TIER_DISPLAY_MAP["UNMATCHED"])
        label, dark_fg, dark_bg, light_fg, light_bg = info
        is_light = self._theme_mode == "light"
        cell.setText(label)
        cell.setForeground(QColor(light_fg if is_light else dark_fg))
        cell.setBackground(QColor(light_bg if is_light else dark_bg))
        cell.setTextAlignment(Qt.AlignmentFlag.AlignCenter)

    def _style_sim_cell(self, cell: QTableWidgetItem, sim: Any) -> None:
        cell.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        if sim is None:
            return
        try:
            val = float(sim)
        except (TypeError, ValueError):
            return
        is_light = self._theme_mode == "light"
        if val >= 85.0:
            cell.setForeground(QColor("#166534" if is_light else "#86EFAC"))
        elif val >= 65.0:
            cell.setForeground(QColor("#92400E" if is_light else "#FCD34D"))
        else:
            cell.setForeground(QColor("#64748B" if is_light else "#9AA4C4"))

    def _load_preview_pixmap(self, file_path: str) -> QPixmap:
        dpr = max(1.0, float(self.devicePixelRatioF() if hasattr(self, "devicePixelRatioF") else 1.0))
        target_w = max(240, int(self.preview_label.width() * dpr)) if self.preview_label.width() > 40 else int(420 * dpr)
        target_h = max(160, int(self.preview_label.height() * dpr)) if self.preview_label.height() > 40 else int(260 * dpr)
        key = (file_path, target_w // 16, target_h // 16, int(round(dpr * 10)))
        cached = self._preview_cache.get(key)
        if cached is not None:
            self._preview_cache.move_to_end(key)
            return cached
        reader = QImageReader(file_path)
        reader.setAutoTransform(True)
        orig_size = reader.size()
        if orig_size.isValid() and orig_size.width() > 0 and orig_size.height() > 0:
            scaled_sz = orig_size.scaled(target_w, target_h, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(scaled_sz)
        img = reader.read()
        pix = QPixmap.fromImage(img) if not img.isNull() else QPixmap()
        if not pix.isNull():
            pix.setDevicePixelRatio(dpr)
            self._preview_cache[key] = pix
            self._preview_cache.move_to_end(key)
            while len(self._preview_cache) > 64:
                self._preview_cache.popitem(last=False)
        return pix

    def _refresh_current_preview(self) -> None:
        if not self._preview_source_path:
            return
        pix = self._load_preview_pixmap(self._preview_source_path)
        if not pix.isNull():
            self.preview_label.setPixmap(pix)

    def _build_ui(self) -> None:
        root = QWidget()
        self.setCentralWidget(root)
        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(10, 8, 10, 8)
        main_layout.setSpacing(6)

        # 1. Drop & Control Header
        top_box = QGroupBox("批量输入与运行控制（支持直接拖入文件夹或单图）")
        top_layout = QVBoxLayout(top_box)
        top_layout.setContentsMargins(10, 6, 10, 8)
        top_layout.setSpacing(6)

        row1 = QHBoxLayout()
        self.input_edit = QLineEdit()
        self.input_edit.setPlaceholderText("请拖入文件夹/图片、直接粘贴图片或 http(s):// 图片链接，或点右侧选择...")
        self.input_edit.returnPressed.connect(self._start_batch)
        btn_pick_dir = QPushButton("选择文件夹")
        btn_pick_dir.clicked.connect(self._pick_folder)
        btn_pick_files = QPushButton("选择图片")
        btn_pick_files.clicked.connect(self._pick_files)
        self.btn_paste_clipboard = QPushButton("📋 粘贴图片")
        self.btn_paste_clipboard.clicked.connect(self._paste_clipboard_image)
        self.btn_toggle_theme = QPushButton("☀️ 日间模式")
        self.btn_toggle_theme.setToolTip("在夜间模式与日间模式之间切换（自动记忆）")
        self.btn_toggle_theme.clicked.connect(self._toggle_theme_mode)
        row1.addWidget(QLabel("输入路径:"))
        row1.addWidget(self.input_edit, 1)
        row1.addWidget(make_flow_row([btn_pick_dir, btn_pick_files, self.btn_paste_clipboard, self.btn_toggle_theme]))
        top_layout.addLayout(row1)

        row2 = QHBoxLayout()
        self.output_edit = QLineEdit(self.config.default_output_dir)
        self.output_edit.setPlaceholderText("默认：<输入目录>/_acg_tracer_output")
        btn_pick_out = QPushButton("输出目录")
        btn_pick_out.clicked.connect(self._pick_output_dir)

        self.mode_combo = QComboBox()
        self.mode_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.mode_combo.setMinimumContentsLength(10)
        self.mode_combo.addItem("复制归类 (安全默认，不动原图)", "copy")
        self.mode_combo.addItem("移动归类 (附一键回滚脚本)", "move")
        self.mode_combo.addItem("仅生成文档报告 (不复制/移动)", "report_only")
        idx_mode = self.mode_combo.findData(self.config.organize_mode)
        if idx_mode >= 0:
            self.mode_combo.setCurrentIndex(idx_mode)

        self.btn_start = QPushButton("▶ 开始批量溯源")
        self.btn_start.setObjectName("primaryBtn")
        self.btn_start.clicked.connect(self._start_batch)

        self.btn_pause = QPushButton("⏸ 暂停")
        self.btn_pause.setEnabled(False)
        self.btn_pause.clicked.connect(self._pause_batch)

        row2.addWidget(QLabel("输出目录:"))
        row2.addWidget(self.output_edit, 1)
        row2.addWidget(btn_pick_out)
        row2.addWidget(make_flow_row([QLabel("归类方式:"), self.mode_combo, self.btn_start, self.btn_pause]))
        top_layout.addLayout(row2)

        row3 = QHBoxLayout()
        self.progress_bar = QProgressBar()
        self.progress_bar.setValue(0)
        self.stats_label = QLabel("待开始 · 支持断点续传 & 文件名 PID/drawn_by 极速识别")
        self.stats_label.setWordWrap(True)
        self.stats_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        row3.addWidget(self.progress_bar, 1)
        row3.addWidget(self.stats_label, 1)
        top_layout.addLayout(row3)

        main_layout.addWidget(top_box)

        # Prominent SauceNAO quota exhaustion alert banner (hidden until triggered)
        self.quota_alert_banner = QFrame()
        self.quota_alert_banner.setObjectName("quotaAlertBanner")
        alert_layout = QVBoxLayout(self.quota_alert_banner)
        alert_layout.setContentsMargins(12, 8, 12, 8)
        alert_layout.setSpacing(6)
        self.quota_alert_label = QLabel("")
        self.quota_alert_label.setObjectName("quotaAlertLabel")
        self.quota_alert_label.setWordWrap(True)
        btn_open_keys = QPushButton("去设置补充 Key")
        btn_open_keys.clicked.connect(self._focus_saucenao_keys_tab)
        self.btn_get_saucenao_key = QPushButton("去浏览器获取 API Key")
        self.btn_get_saucenao_key.clicked.connect(self._open_saucenao_api_page)
        self.btn_banner_toggle_saucenao = QPushButton("恢复 SauceNAO")
        self.btn_banner_toggle_saucenao.clicked.connect(self._toggle_saucenao_pause)
        self.btn_banner_toggle_saucenao.hide()
        btn_dismiss_alert = QPushButton("忽略")
        btn_dismiss_alert.clicked.connect(self._dismiss_quota_alert)
        alert_layout.addWidget(self.quota_alert_label)
        alert_layout.addWidget(
            make_flow_row([self.btn_banner_toggle_saucenao, btn_open_keys, self.btn_get_saucenao_key, btn_dismiss_alert])
        )
        self.quota_alert_banner.hide()
        main_layout.addWidget(self.quota_alert_banner)

        # Interactive human-verification prompt banner (hidden until Ascii2d challenge appears)
        self.human_verify_banner = QFrame()
        self.human_verify_banner.setObjectName("humanVerifyBanner")
        hv_layout = QVBoxLayout(self.human_verify_banner)
        hv_layout.setContentsMargins(12, 8, 12, 8)
        hv_layout.setSpacing(6)
        self.human_verify_label = QLabel("")
        self.human_verify_label.setObjectName("humanVerifyLabel")
        self.human_verify_label.setWordWrap(True)
        self.btn_verify_continue = QPushButton("✅ 我已完成验证，继续")
        self.btn_verify_continue.setObjectName("primaryBtn")
        self.btn_verify_continue.clicked.connect(self._on_verify_continue)
        self.btn_verify_skip = QPushButton("⏭ 跳过 Ascii2d")
        self.btn_verify_skip.clicked.connect(self._on_verify_skip)
        hv_layout.addWidget(self.human_verify_label)
        hv_layout.addWidget(make_flow_row([self.btn_verify_continue, self.btn_verify_skip]))
        self.human_verify_banner.hide()
        main_layout.addWidget(self.human_verify_banner)

        # 2. Main Tabs
        self.tabs = QTabWidget()
        self.tabs.setUsesScrollButtons(True)
        self.tabs.addTab(self._build_results_tab(), "1. 批量结果与单图审阅")
        self.tabs.addTab(self._build_orca_tab(), "2. Orca 自定义 Agent 协同")
        self.tabs.addTab(self._build_settings_tab(), "3. 引擎与代理设置")
        self.tabs.addTab(self._build_history_tab(), "4. 历史记录")
        self.tabs.currentChanged.connect(self._on_main_tab_changed)
        main_layout.addWidget(self.tabs, 1)

        sb = self.statusBar()
        sb.setSizeGripEnabled(False)
        self.notice_label = QLabel("💬 就绪 · 操作消息与引擎提醒将显示在此处，不会覆盖上方进度")
        self.notice_label.setObjectName("noticeLabel")
        self.notice_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        sb.addWidget(self.notice_label, 1)

    def _show_notice(self, message: str, level: str = "info") -> None:
        self._last_notice_msg = message
        self._last_notice_level = level
        if self._theme_mode == "light":
            colors = {
                "info": "#2E418A",
                "success": "#176B46",
                "warn": "#9A4B08",
                "error": "#B42318",
            }
            default_col = "#2E418A"
        else:
            colors = {
                "info": "#B9C7F0",
                "success": "#7EE2B8",
                "warn": "#FFD099",
                "error": "#FF9B9B",
            }
            default_col = "#B9C7F0"
        color = colors.get(level, default_col)
        self.notice_label.setStyleSheet(f"color: {color}; font-size: 12px;")
        self.notice_label.setText(message)
        self.notice_label.setToolTip(message)

    def _apply_theme(self, mode: str, persist: bool = False) -> None:
        norm = "light" if str(mode).lower() == "light" else "dark"
        self._theme_mode = norm
        self.config.theme_mode = norm
        self.setStyleSheet(LIGHT_STYLE if norm == "light" else DARK_STYLE)
        if hasattr(self, "btn_toggle_theme"):
            self.btn_toggle_theme.setText("🌙 夜间模式" if norm == "light" else "☀️ 日间模式")
        if hasattr(self, "theme_combo"):
            self.theme_combo.blockSignals(True)
            idx = self.theme_combo.findData(norm)
            if idx >= 0:
                self.theme_combo.setCurrentIndex(idx)
            self.theme_combo.blockSignals(False)
        if hasattr(self, "notice_label"):
            self._show_notice(self._last_notice_msg, self._last_notice_level)
        if self._selected_item() is not None:
            self._on_table_selection_changed()
        if persist and self._config_path is not None:
            try:
                self.config.save(self._config_path)
            except Exception:
                pass

    def _toggle_theme_mode(self) -> None:
        next_mode = "light" if self._theme_mode != "light" else "dark"
        self._apply_theme(next_mode, persist=True)
        self._show_notice(
            "☀️ 已切换至日间模式（偏好已保存）" if next_mode == "light" else "🌙 已切换至夜间模式（偏好已保存）",
            "info",
        )

    def _on_theme_combo_changed(self) -> None:
        mode = str(self.theme_combo.currentData() or "dark")
        if mode != self._theme_mode:
            self._apply_theme(mode, persist=True)
            self._show_notice(
                "☀️ 已切换至日间模式" if mode == "light" else "🌙 已切换至夜间模式",
                "info",
            )

    def _build_results_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        filter_widgets: list[QWidget] = []
        self.filter_buttons: dict[str, QPushButton] = {}
        for key, label in [
            ("ALL", "全部"),
            ("MATCHED", "🟢 已确定来源"),
            ("AMBIGUOUS", "🟡 疑似待裁决"),
            ("UNMATCHED", "🔴 未找到"),
            ("AI_LOCAL", "🤖 本地AI图"),
            ("FILENAME", "⚡ 文件名命中"),
        ]:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setChecked(key == "ALL")
            btn.clicked.connect(lambda _=False, k=key: self._set_filter(k))
            self.filter_buttons[key] = btn
            filter_widgets.append(btn)

        self.btn_organize = QPushButton("📦 按当前结果安全归档")
        self.btn_organize.setObjectName("accentBtn")
        self.btn_organize.clicked.connect(self._organize_now)

        self.btn_open_gallery = QPushButton("🌐 打开离线画廊")
        self.btn_open_gallery.clicked.connect(self._open_gallery_html)

        self.btn_goto_orca = QPushButton("🐋 交给 Orca Agent 处理 →")
        self.btn_goto_orca.setObjectName("primaryBtn")
        self.btn_goto_orca.clicked.connect(lambda: self.tabs.setCurrentIndex(1))

        filter_widgets.extend([self.btn_organize, self.btn_open_gallery, self.btn_goto_orca])
        layout.addWidget(make_flow_row(filter_widgets, h_spacing=6, v_spacing=6))

        splitter = QSplitter(Qt.Orientation.Horizontal)

        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.setSpacing(6)

        self.sort_combo = QComboBox()
        self.sort_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.sort_combo.setMinimumContentsLength(10)
        for label, col, order in [
            ("默认顺序", -1, Qt.SortOrder.AscendingOrder),
            ("相似度：高 → 低", 3, Qt.SortOrder.DescendingOrder),
            ("相似度：低 → 高", 3, Qt.SortOrder.AscendingOrder),
            ("分级优先 (已确定 → 未找到)", 1, Qt.SortOrder.AscendingOrder),
            ("最佳引擎 (A → Z)", 2, Qt.SortOrder.AscendingOrder),
            ("画师名 (A → Z)", 4, Qt.SortOrder.AscendingOrder),
            ("文件名 (A → Z)", 0, Qt.SortOrder.AscendingOrder),
            ("文件名 (Z → A)", 0, Qt.SortOrder.DescendingOrder),
        ]:
            self.sort_combo.addItem(label, (col, int(order.value)))
        self.sort_combo.currentIndexChanged.connect(self._on_sort_combo_changed)

        self.btn_toggle_saucenao = QPushButton("⏸ 停用 SauceNAO")
        self.btn_toggle_saucenao.setCheckable(True)
        self.btn_toggle_saucenao.setToolTip("当 SauceNAO 频次受限或较慢时，可手动在本批中暂停/恢复 SauceNAO，不影响其他引擎")
        self.btn_toggle_saucenao.clicked.connect(self._toggle_saucenao_pause)

        self.btn_rerun_unresolved = QPushButton("🔄 重跑疑似/未找到")
        self.btn_rerun_unresolved.setToolTip("保留已确定条目缓存，仅清空并重跑 AMBIGUOUS / UNMATCHED 项（含启用 Ascii2d 浏览器补搜）")
        self.btn_rerun_unresolved.clicked.connect(self._rerun_unresolved_batch)

        self.btn_open_history = QPushButton("🕒 历史记录")
        self.btn_open_history.setToolTip("查看以往扫描过的批次与图片记录，无需重新扫描文件夹")
        self.btn_open_history.clicked.connect(lambda: self.tabs.setCurrentIndex(3))

        self.table_count_label = QLabel("当前显示: 0 / 0 项")
        self.table_count_label.setObjectName("mutedLabel")
        left_layout.addWidget(
            make_flow_row(
                [
                    QLabel("排序:"),
                    self.sort_combo,
                    self.btn_toggle_saucenao,
                    self.btn_rerun_unresolved,
                    self.btn_open_history,
                    self.table_count_label,
                ],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["文件名", "分级", "最佳引擎", "相似度", "画师", "作品/角色", "判定说明"])
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.table.setWordWrap(False)
        self.table.verticalHeader().setDefaultSectionSize(28)
        self.table.cellDoubleClicked.connect(lambda *_: self._open_selected_origin())

        header = self.table.horizontalHeader()
        header.setStretchLastSection(False)
        header.setSectionsClickable(True)
        header.setSortIndicatorShown(True)
        header.sectionClicked.connect(self._on_table_header_clicked)
        for col_idx, init_width in enumerate([165, 96, 108, 76, 128, 170, 340]):
            header.setSectionResizeMode(col_idx, QHeaderView.ResizeMode.Interactive)
            self.table.setColumnWidth(col_idx, init_width)

        self.table.itemSelectionChanged.connect(self._on_table_selection_changed)
        left_layout.addWidget(self.table, 1)
        splitter.addWidget(left_panel)

        detail_panel = QWidget()
        detail_layout = QVBoxLayout(detail_panel)
        detail_layout.setContentsMargins(4, 0, 4, 0)
        detail_layout.setSpacing(6)
        self.preview_label = QLabel("点击左侧任意行查看原图与全部候选出处")
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(140)
        self.preview_label.setWordWrap(True)
        self.preview_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.preview_label.setObjectName("previewLabel")
        detail_layout.addWidget(self.preview_label)

        btn_mark_matched = QPushButton("标为已确定")
        btn_mark_matched.clicked.connect(lambda: self._override_selected_tier("MATCHED"))
        btn_mark_unmatched = QPushButton("标为未找到")
        btn_mark_unmatched.clicked.connect(lambda: self._override_selected_tier("UNMATCHED"))
        self.btn_download_hd = QPushButton("⬇ 下载高清原图")
        self.btn_download_hd.clicked.connect(self._download_selected_hd)
        self.btn_open_ascii2d = QPushButton("🌐 Ascii2d 搜此图")
        self.btn_open_ascii2d.setToolTip(
            "自动在可见浏览器上传当前原图至 Ascii2d 并回填结果；批搜运行中则复制原图路径供网页「选择文件」Ctrl+V 上传"
        )
        self.btn_open_ascii2d.clicked.connect(self._open_selected_in_ascii2d)
        btn_open_folder = QPushButton("打开所在文件夹")
        btn_open_folder.clicked.connect(self._reveal_selected_file)
        detail_layout.addWidget(
            make_flow_row(
                [btn_mark_matched, btn_mark_unmatched, self.btn_download_hd, self.btn_open_ascii2d, btn_open_folder],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.btn_copy_pid = QPushButton("📋 复制 PID")
        self.btn_copy_pid.setEnabled(False)
        self.btn_copy_pid.clicked.connect(lambda: self._copy_detail_field("PID", self._sel_pid))
        self.btn_copy_author_id = QPushButton("📋 复制作者ID")
        self.btn_copy_author_id.setEnabled(False)
        self.btn_copy_author_id.clicked.connect(lambda: self._copy_detail_field("作者ID", self._sel_author_id))
        self.btn_copy_username = QPushButton("📋 复制用户名")
        self.btn_copy_username.setEnabled(False)
        self.btn_copy_username.clicked.connect(lambda: self._copy_detail_field("用户名", self._sel_username))
        self.btn_open_origin = QPushButton("🔗 打开原出处")
        self.btn_open_origin.setEnabled(False)
        self.btn_open_origin.clicked.connect(self._open_selected_origin)
        detail_layout.addWidget(
            make_flow_row(
                [self.btn_copy_pid, self.btn_copy_author_id, self.btn_copy_username, self.btn_open_origin],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.btn_social_follow = QPushButton("⭐ 关注作者")
        self.btn_social_follow.setEnabled(False)
        self.btn_social_follow.clicked.connect(self._on_social_follow_clicked)
        self.social_follow_label = QLabel("选中识别出 Pixiv / X 作者的条目可查看关注状态")
        self.social_follow_label.setObjectName("mutedLabel")
        self.social_follow_label.setWordWrap(True)
        social_wrap = QVBoxLayout()
        social_wrap.setSpacing(4)
        social_wrap.addWidget(make_flow_row([self.btn_social_follow], h_spacing=6, v_spacing=4))
        social_wrap.addWidget(self.social_follow_label)
        detail_layout.addLayout(social_wrap)

        self.detail_browser = QTextBrowser()
        self.detail_browser.setOpenExternalLinks(True)
        self.detail_browser.setMinimumHeight(120)
        detail_layout.addWidget(self.detail_browser, 1)

        detail_scroll = QScrollArea()
        detail_scroll.setWidgetResizable(True)
        detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        detail_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        detail_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        detail_scroll.setWidget(detail_panel)

        splitter.addWidget(detail_scroll)
        splitter.setSizes([720, 480])
        layout.addWidget(splitter, 1)
        return page

    def _build_orca_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)

        self.orca_status_label = QLabel("Orca 状态：检测中...")
        self.orca_status_label.setWordWrap(True)
        btn_refresh_orca = QPushButton("🔄 刷新 Orca 环境与会话列表")
        btn_refresh_orca.clicked.connect(self._refresh_orca_environment)
        status_row = QHBoxLayout()
        status_row.addWidget(self.orca_status_label, 1)
        status_row.addWidget(btn_refresh_orca)
        layout.addLayout(status_row)

        splitter = QSplitter(Qt.Orientation.Horizontal)

        # Left config panel (split into launch vs handoff tabs)
        cfg_box = QGroupBox("Orca Agent 启动 / 交接参数")
        cfg_layout = QVBoxLayout(cfg_box)
        cfg_layout.setContentsMargins(8, 8, 8, 8)
        cfg_layout.setSpacing(6)

        self.orca_mode_tabs = QTabWidget()
        self.orca_mode_tabs.setObjectName("subTabs")
        self.orca_mode_tabs.setUsesScrollButtons(True)

        # Sub-tab 0: New Orca session (agent launch)
        launch_scroll = QScrollArea()
        launch_scroll.setWidgetResizable(True)
        launch_scroll.setFrameShape(QFrame.Shape.NoFrame)
        launch_page = QWidget()
        launch_form = QFormLayout(launch_page)
        launch_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        launch_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.orca_agent_combo = QComboBox()
        self.orca_agent_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.orca_agent_combo.setMinimumContentsLength(10)
        launch_form.addRow("Agent 类型:", self.orca_agent_combo)

        self.orca_worktree_combo = QComboBox()
        self.orca_worktree_combo.setEditable(True)
        self.orca_worktree_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.orca_worktree_combo.setMinimumContentsLength(10)
        launch_form.addRow("工作区:", self.orca_worktree_combo)

        self.orca_surface_combo = QComboBox()
        self.orca_surface_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.orca_surface_combo.setMinimumContentsLength(10)
        self.orca_surface_combo.addItem("跟随 Orca 设置 (auto)", "auto")
        self.orca_surface_combo.addItem("对话界面 (chat)", "chat")
        self.orca_surface_combo.addItem("终端界面 (terminal)", "terminal")
        idx_surf = self.orca_surface_combo.findData(self.config.orca_default_surface)
        if idx_surf >= 0:
            self.orca_surface_combo.setCurrentIndex(idx_surf)
        launch_form.addRow("打开界面:", self.orca_surface_combo)

        self.orca_model_edit = QLineEdit(self.config.orca_default_model)
        self.orca_model_edit.setPlaceholderText("留空使用 Orca 默认模型")
        launch_form.addRow("模型:", self.orca_model_edit)

        self.orca_effort_combo = QComboBox()
        for eff in ["", "low", "medium", "high", "xhigh"]:
            self.orca_effort_combo.addItem(eff or "默认 (不指定)", eff)
        idx_eff = self.orca_effort_combo.findData(self.config.orca_default_effort)
        if idx_eff >= 0:
            self.orca_effort_combo.setCurrentIndex(idx_eff)
        launch_form.addRow("推理强度:", self.orca_effort_combo)

        self.chk_orca_focus = _ContrastCheckBox("启动后聚焦 Orca 标签页")
        self.chk_orca_focus.setToolTip("启动后自动前置聚焦到 Orca 标签页 (--focus)")
        self.chk_orca_focus.setChecked(self.config.orca_focus_on_launch)
        launch_form.addRow("", self.chk_orca_focus)

        launch_scroll.setWidget(launch_page)
        self.orca_mode_tabs.addTab(launch_scroll, "新建会话 (launch)")

        # Sub-tab 1: Handoff to an existing Orca session
        handoff_scroll = QScrollArea()
        handoff_scroll.setWidgetResizable(True)
        handoff_scroll.setFrameShape(QFrame.Shape.NoFrame)
        handoff_page = QWidget()
        handoff_form = QFormLayout(handoff_page)
        handoff_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        handoff_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.orca_session_combo = QComboBox()
        self.orca_session_combo.setEditable(True)
        self.orca_session_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.orca_session_combo.setMinimumContentsLength(10)
        handoff_form.addRow("目标会话:", self.orca_session_combo)

        self.orca_subject_edit = QLineEdit("二次元批量图片溯源与整理任务")
        self.orca_subject_edit.setPlaceholderText("输入交接消息主题 (--subject)")
        handoff_form.addRow("交接主题:", self.orca_subject_edit)

        handoff_hint_wrap = QWidget()
        handoff_hint_layout = QVBoxLayout(handoff_hint_wrap)
        handoff_hint_layout.setContentsMargins(0, 0, 0, 0)
        handoff_hint = QLabel("将右侧任务指令作为 handoff 消息直接投递给所选运行中会话，无需新建对话。")
        handoff_hint.setWordWrap(True)
        handoff_hint.setObjectName("mutedLabel")
        handoff_hint_layout.addWidget(handoff_hint)
        handoff_form.addRow(handoff_hint_wrap)

        handoff_scroll.setWidget(handoff_page)
        self.orca_mode_tabs.addTab(handoff_scroll, "续传已有会话 (handoff)")
        self.orca_mode_tabs.currentChanged.connect(self._on_orca_mode_tab_changed)
        cfg_layout.addWidget(self.orca_mode_tabs, 1)

        # Shared task template selector across both dispatch modes
        shared_form = QFormLayout()
        shared_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        shared_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.preset_combo = QComboBox()
        self.preset_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.preset_combo.setMinimumContentsLength(10)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)
        btn_save_preset = QPushButton("存为新预设")
        btn_save_preset.clicked.connect(self._save_custom_preset)
        preset_row = QHBoxLayout()
        preset_row.addWidget(self.preset_combo, 1)
        preset_row.addWidget(btn_save_preset)
        shared_form.addRow("任务模板:", preset_row)
        cfg_layout.addLayout(shared_form)

        splitter.addWidget(cfg_box)

        # Right prompt editor & execution monitor
        right_box = QGroupBox("派发指令编辑器")
        right_layout = QVBoxLayout(right_box)
        right_layout.setContentsMargins(8, 8, 8, 8)
        right_layout.setSpacing(6)

        self.prompt_edit = QPlainTextEdit()
        self.prompt_edit.setMinimumHeight(80)
        self.prompt_edit.setPlaceholderText("选择或编辑要发送给 Orca Agent 的任务指令...")
        right_layout.addWidget(self.prompt_edit, 2)

        btn_rerender = QPushButton("刷新模板路径变量")
        btn_rerender.clicked.connect(self._on_preset_changed)

        self.btn_dispatch_orca = QPushButton("🚀 启动新 Orca 会话")
        self.btn_dispatch_orca.setObjectName("primaryBtn")
        self.btn_dispatch_orca.clicked.connect(self._dispatch_to_orca)

        self.btn_read_orca = QPushButton("📥 读取 Agent 最新进展")
        self.btn_read_orca.clicked.connect(self._read_orca_reply)

        right_layout.addWidget(
            make_flow_row([btn_rerender, self.btn_read_orca, self.btn_dispatch_orca], h_spacing=6, v_spacing=6)
        )

        self.orca_log_edit = QPlainTextEdit()
        self.orca_log_edit.setMinimumHeight(64)
        self.orca_log_edit.setReadOnly(True)
        self.orca_log_edit.setPlaceholderText("这里会显示 Orca 派发回执、会话 Handle 与 Agent 最新输出...")
        right_layout.addWidget(self.orca_log_edit, 1)

        splitter.addWidget(right_box)
        splitter.setSizes([480, 720])
        layout.addWidget(splitter, 1)
        return page

    def _build_settings_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(6, 6, 12, 6)
        layout.setSpacing(10)

        net_box = QGroupBox("网络代理、文件名识别与 API 配置")
        net_form = QFormLayout(net_box)
        net_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        net_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.proxy_edit = QLineEdit(self.config.proxy_url)
        self.proxy_edit.setPlaceholderText("如 http://127.0.0.1:7897（国内直连留空即可）")

        keys_panel = QWidget()
        keys_layout = QVBoxLayout(keys_panel)
        keys_layout.setContentsMargins(0, 0, 0, 0)
        keys_layout.setSpacing(4)
        self.saucenao_keys_edit = QPlainTextEdit("\n".join(self.config.resolved_saucenao_api_keys()))
        self.saucenao_keys_edit.setMaximumHeight(90)
        self.saucenao_keys_edit.setPlaceholderText(
            "可选：填入 1 个或多个 SauceNAO API Key（每行一个或用逗号分隔；每个免费账号约 100 次/天，用尽后自动切换下一个）"
        )
        self.saucenao_key_count_label = QLabel()
        self.saucenao_key_count_label.setObjectName("mutedLabel")
        self.saucenao_key_count_label.setWordWrap(True)
        self.saucenao_keys_edit.textChanged.connect(self._update_saucenao_key_count)
        self._update_saucenao_key_count()
        keys_layout.addWidget(self.saucenao_keys_edit)
        keys_layout.addWidget(self.saucenao_key_count_label)

        self.saucenao_key_guide_card = QFrame()
        self.saucenao_key_guide_card.setObjectName("keyGuideCard")
        guide_layout = QVBoxLayout(self.saucenao_key_guide_card)
        guide_layout.setContentsMargins(10, 8, 10, 8)
        guide_layout.setSpacing(4)
        self.saucenao_key_guide_label = QLabel(
            "获取 SauceNAO API Key：\n"
            "1. 打开 saucenao.com/user.php 注册或登录 SauceNAO 账号；\n"
            "2. 打开 API 页面（user.php?page=search-api），复制页面上的 API Key；\n"
            "3. 粘贴到上方输入框（每行一个或用逗号分隔），保存后立即生效。\n"
            "提示：未配置时使用网页匿名额度；免费账号有每 30 秒及每日请求额度限制（约 4 次/30 秒、100 次/天，以 API 页面实时显示为准）。"
        )
        self.saucenao_key_guide_label.setObjectName("mutedLabel")
        self.saucenao_key_guide_label.setWordWrap(True)
        guide_layout.addWidget(self.saucenao_key_guide_label)

        self.btn_open_saucenao_api_page = QPushButton("🌐 打开 SauceNAO API 页面获取 Key")
        self.btn_open_saucenao_api_page.setToolTip(
            "在系统浏览器打开 https://saucenao.com/user.php?page=search-api 复制 API Key"
        )
        self.btn_open_saucenao_api_page.clicked.connect(self._open_saucenao_api_page)
        self.btn_open_saucenao_account_page = QPushButton("注册 / 登录账号")
        self.btn_open_saucenao_account_page.setToolTip(
            "在系统浏览器打开 https://saucenao.com/user.php 注册或登录 SauceNAO 账号"
        )
        self.btn_open_saucenao_account_page.clicked.connect(self._open_saucenao_account_page)
        guide_layout.addWidget(
            make_flow_row([self.btn_open_saucenao_api_page, self.btn_open_saucenao_account_page], h_spacing=8, v_spacing=6)
        )
        keys_layout.addWidget(self.saucenao_key_guide_card)

        self.chk_fn_skip = _ContrastCheckBox("文件名含 pid / drawn_by / yande.re 等时直接识别并跳过反向搜图（强烈推荐）")
        self.chk_fn_skip.setChecked(self.config.skip_reverse_search_on_filename_match)
        self.chk_fn_enrich = _ContrastCheckBox("自动联网补全文件名 PID / 32位MD5 的画师名、角色与作品（不耗识图额度）")
        self.chk_fn_enrich.setChecked(self.config.enrich_filename_metadata)
        self.chk_thumb_verify = _ContrastCheckBox("启用疑似结果缩略图 dHash 二次视觉复核（过滤同角色构图不符误判）")
        self.chk_thumb_verify.setChecked(self.config.enable_thumbnail_dhash_verify)
        self.chk_write_meta = _ContrastCheckBox("复制/移动归档时无损写回 XMP/EXIF/PNG 元数据（画师 / 出处 / 标签）")
        self.chk_write_meta.setChecked(self.config.write_metadata_on_organize)
        self.chk_saucenao_auto_pause = _ContrastCheckBox(
            "遇到 SauceNAO 速率限制时立即暂时停用 SauceNAO（不阻塞等待，冷却后自动恢复）"
        )
        self.chk_saucenao_auto_pause.setChecked(self.config.saucenao_auto_pause_on_rate_limit)

        self.ehentai_cookies_edit = QLineEdit(self.config.ehentai_cookies)
        self.ehentai_cookies_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.ehentai_cookies_edit.setPlaceholderText("可选：E-Hentai Cookie (ipb_member_id=...; ipb_pass_hash=...)")

        self.theme_combo = QComboBox()
        self.theme_combo.addItem("🌙 夜间模式 (Dark)", "dark")
        self.theme_combo.addItem("☀️ 日间模式 (Light)", "light")
        idx_theme = self.theme_combo.findData(self._theme_mode)
        if idx_theme >= 0:
            self.theme_combo.setCurrentIndex(idx_theme)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_combo_changed)

        self.concurrency_spin = QSpinBox()
        self.concurrency_spin.setRange(1, 8)
        self.concurrency_spin.setValue(self.config.max_concurrency)

        net_form.addRow("界面外观:", self.theme_combo)
        net_form.addRow("本机代理地址:", self.proxy_edit)
        net_form.addRow("SauceNAO API Keys:", keys_panel)
        net_form.addRow("E-Hentai Cookie:", self.ehentai_cookies_edit)
        net_form.addRow("快速引擎并发数:", self.concurrency_spin)
        net_form.addRow("", self.chk_fn_skip)
        net_form.addRow("", self.chk_fn_enrich)
        net_form.addRow("", self.chk_thumb_verify)
        net_form.addRow("", self.chk_write_meta)
        net_form.addRow("", self.chk_saucenao_auto_pause)
        layout.addWidget(net_box)

        eng_box = QGroupBox("第一阶段：快速 HTTP/API 引擎池")
        eng_box_layout = QVBoxLayout(eng_box)
        self.fast_engine_checks: dict[str, QCheckBox] = {}
        fast_defs = [
            ("saucenao", "SauceNAO"),
            ("tracemoe", "Trace.moe"),
            ("ascii2d", "Ascii2d"),
            ("iqdb", "Iqdb"),
            ("soutubot", "搜图Bot"),
            ("animetrace", "AnimeTrace"),
            ("copyseeker", "Copyseeker"),
            ("baidu", "百度识图"),
            ("ehentai", "E-Hentai (本子/画集)"),
        ]
        fast_widgets: list[QWidget] = []
        for eid, label in fast_defs:
            cb = _ContrastCheckBox(label)
            cb.setChecked(eid in self.config.enabled_fast_engines)
            self.fast_engine_checks[eid] = cb
            fast_widgets.append(cb)
        eng_box_layout.addWidget(make_flow_row(fast_widgets, h_spacing=14, v_spacing=8))
        layout.addWidget(eng_box)

        br_box = QGroupBox("第二阶段：重度网页引擎补搜（仅针对第一阶段未命中/疑似图片）")
        br_box_layout = QVBoxLayout(br_box)
        self.chk_browser_fallback = _ContrastCheckBox("启用 Playwright 浏览器补搜")
        self.chk_browser_fallback.setChecked(self.config.enable_browser_fallback)
        self.browser_engine_checks: dict[str, QCheckBox] = {}
        br_widgets: list[QWidget] = [self.chk_browser_fallback]
        for eid, label in [
            ("google_lens", "Google Lens"),
            ("yandex", "Yandex Images"),
            ("ascii2d", "Ascii2d (可见窗口·遇验证等手动点击)"),
        ]:
            cb = _ContrastCheckBox(label)
            cb.setChecked(eid in self.config.enabled_browser_engines)
            self.browser_engine_checks[eid] = cb
            br_widgets.append(cb)
        self.chk_headless = _ContrastCheckBox("后台无头静默运行")
        self.chk_headless.setChecked(self.config.browser_headless)
        br_widgets.append(self.chk_headless)
        br_box_layout.addWidget(make_flow_row(br_widgets, h_spacing=14, v_spacing=8))
        layout.addWidget(br_box)

        chrome_box = QGroupBox("浏览器复用与 Ascii2d 直连（优先接管已开启远程调试的 Chrome / Edge）")
        chrome_grid = QGridLayout(chrome_box)
        self.chk_prefer_existing_cdp = _ContrastCheckBox(
            "优先复用已开启远程调试的 Chrome / Edge（自动读取 DevToolsActivePort）"
        )
        self.chk_prefer_existing_cdp.setChecked(self.config.prefer_existing_cdp)
        self.chk_prefer_existing_cdp.setToolTip(
            "在 Chrome 打开 chrome://inspect/#remote-debugging 并勾选 Allow remote debugging。\n"
            "接管已有浏览器时仅新开并关闭程序自己的标签页，绝不关闭你的浏览器或影响已有标签页。"
        )
        chrome_grid.addWidget(self.chk_prefer_existing_cdp, 0, 0, 1, 3)

        chrome_grid.addWidget(QLabel("CDP 地址:"), 1, 0)
        self.cdp_endpoint_edit = QLineEdit(self.config.cdp_endpoint_url)
        self.cdp_endpoint_edit.setPlaceholderText("留空自动发现；也可填 ws://... 或 127.0.0.1:2529")
        chrome_grid.addWidget(self.cdp_endpoint_edit, 1, 1)
        self.btn_detect_cdp = QPushButton("检测调试端口")
        self.btn_detect_cdp.clicked.connect(self._refresh_cdp_probe_status)
        chrome_grid.addWidget(self.btn_detect_cdp, 1, 2)

        self.cdp_status_label = QLabel()
        self.cdp_status_label.setObjectName("mutedLabel")
        self.cdp_status_label.setWordWrap(True)
        chrome_grid.addWidget(self.cdp_status_label, 2, 0, 1, 3)
        self._refresh_cdp_probe_status()

        self.chk_use_system_chrome = _ContrastCheckBox("未检测到远程调试时，启动统一专属 Chrome / Edge 窗口")
        self.chk_use_system_chrome.setChecked(self.config.use_system_chrome)
        self.chk_use_system_chrome.setToolTip(
            "若未开启远程调试或连接失败，自动以统一配置目录启动本机 Chrome/Edge。\n"
            "登录一次 Pixiv / X / 通过一次验证后所有功能共享该会话，绝不伪装指纹或代点验证。"
        )
        chrome_grid.addWidget(self.chk_use_system_chrome, 3, 0, 1, 3)

        chrome_grid.addWidget(QLabel("浏览器路径:"), 4, 0)
        self.browser_exe_edit = QLineEdit(self.config.browser_executable)
        self.browser_exe_edit.setPlaceholderText("留空自动查找 Chrome / Edge")
        chrome_grid.addWidget(self.browser_exe_edit, 4, 1)
        btn_browse_browser = QPushButton("浏览…")
        btn_browse_browser.clicked.connect(self._pick_browser_executable)
        chrome_grid.addWidget(btn_browse_browser, 4, 2)

        chrome_grid.addWidget(QLabel("统一配置目录:"), 5, 0)
        self.chrome_profile_edit = QLineEdit(self.config.chrome_profile_dir)
        self.chrome_profile_edit.setPlaceholderText(str(APP_DIR / "browser_profile"))
        chrome_grid.addWidget(self.chrome_profile_edit, 5, 1)
        btn_browse_profile = QPushButton("选择…")
        btn_browse_profile.clicked.connect(self._pick_chrome_profile_dir)
        chrome_grid.addWidget(btn_browse_profile, 5, 2)
        chrome_note = QLabel(
            "提示：Chrome 136+ 开启方法为打开 chrome://inspect/#remote-debugging 勾选 Allow remote debugging。"
            "接管已有浏览器时仅操作本程序新开的标签页；回退目录保存统一会话 Cookie，删除即可重置。"
        )
        chrome_note.setObjectName("mutedLabel")
        chrome_note.setWordWrap(True)
        chrome_grid.addWidget(chrome_note, 6, 0, 1, 3)
        layout.addWidget(chrome_box)

        sys_box = QGroupBox("Windows 资源管理器右键菜单集成（无需管理员权限）")
        sys_layout = QVBoxLayout(sys_box)
        self.ctx_menu_status_label = QLabel()
        self.ctx_menu_status_label.setWordWrap(True)
        self._refresh_context_menu_status()
        btn_install_ctx = QPushButton("安装到右键菜单")
        btn_install_ctx.clicked.connect(self._on_install_context_menu)
        btn_uninstall_ctx = QPushButton("从右键菜单卸载")
        btn_uninstall_ctx.clicked.connect(self._on_uninstall_context_menu)
        sys_layout.addWidget(self.ctx_menu_status_label)
        sys_layout.addWidget(make_flow_row([btn_install_ctx, btn_uninstall_ctx], h_spacing=8, v_spacing=6))
        layout.addWidget(sys_box)

        social_box = QGroupBox("👤 Pixiv / X 账号联动（识别作者后直接检测已关注状态 与 一键关注）")
        social_form = QFormLayout(social_box)
        social_form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
        social_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        pixiv_panel = QWidget()
        pixiv_panel_layout = QVBoxLayout(pixiv_panel)
        pixiv_panel_layout.setContentsMargins(0, 0, 0, 0)
        pixiv_panel_layout.setSpacing(6)
        self.pixiv_sess_edit = QLineEdit(self.config.pixiv_phpsessid)
        self.pixiv_sess_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.pixiv_sess_edit.setPlaceholderText("粘贴 PHPSESSID 或点击下方网页登录自动提取")
        self.pixiv_account_status_label = QLabel()
        self.pixiv_account_status_label.setWordWrap(True)
        self.btn_pixiv_verify = QPushButton("验证 Pixiv")
        self.btn_pixiv_verify.clicked.connect(self._on_verify_pixiv_cookie)
        self.btn_pixiv_browser_login = QPushButton("🌐 浏览器登录 Pixiv")
        self.btn_pixiv_browser_login.clicked.connect(lambda: self._start_social_browser_login("pixiv"))
        self.btn_pixiv_login_confirm = QPushButton("✅ 我已完成浏览器登录，保存")
        self.btn_pixiv_login_confirm.setObjectName("primaryBtn")
        self.btn_pixiv_login_confirm.clicked.connect(self._confirm_social_browser_login)
        self.btn_pixiv_login_confirm.hide()
        self.btn_pixiv_login_cancel = QPushButton("取消登录")
        self.btn_pixiv_login_cancel.clicked.connect(self._cancel_social_browser_login)
        self.btn_pixiv_login_cancel.hide()
        self.btn_pixiv_clear = QPushButton("清除")
        self.btn_pixiv_clear.clicked.connect(self._clear_pixiv_account)
        pixiv_panel_layout.addWidget(self.pixiv_sess_edit)
        pixiv_panel_layout.addWidget(self.pixiv_account_status_label)
        pixiv_panel_layout.addWidget(
            make_flow_row(
                [
                    self.btn_pixiv_verify,
                    self.btn_pixiv_browser_login,
                    self.btn_pixiv_login_confirm,
                    self.btn_pixiv_login_cancel,
                    self.btn_pixiv_clear,
                ],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.x_account_status_label = QLabel()
        self.x_account_status_label.setWordWrap(True)

        x_panel = QWidget()
        x_panel_layout = QVBoxLayout(x_panel)
        x_panel_layout.setContentsMargins(0, 0, 0, 0)
        x_panel_layout.setSpacing(6)
        self.btn_x_browser_login = QPushButton("🌐 浏览器登录 X")
        self.btn_x_browser_login.clicked.connect(lambda: self._start_social_browser_login("x"))
        self.btn_x_login_confirm = QPushButton("✅ 我已完成浏览器登录，保存")
        self.btn_x_login_confirm.setObjectName("primaryBtn")
        self.btn_x_login_confirm.clicked.connect(self._confirm_social_browser_login)
        self.btn_x_login_confirm.hide()
        self.btn_x_login_cancel = QPushButton("取消登录")
        self.btn_x_login_cancel.clicked.connect(self._cancel_social_browser_login)
        self.btn_x_login_cancel.hide()
        # Backwards-compatible aliases pointing to the active/primary buttons
        self.btn_social_login_confirm = self.btn_pixiv_login_confirm
        self.btn_social_login_cancel = self.btn_pixiv_login_cancel
        self.btn_x_clear = QPushButton("清除 X 登录态")
        self.btn_x_clear.clicked.connect(self._clear_x_account)
        x_panel_layout.addWidget(self.x_account_status_label)
        x_panel_layout.addWidget(
            make_flow_row(
                [self.btn_x_browser_login, self.btn_x_login_confirm, self.btn_x_login_cancel, self.btn_x_clear],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.chk_auto_check_follow = _ContrastCheckBox("选中 Pixiv / X 作者条目时自动检测是否已关注")
        self.chk_auto_check_follow.setChecked(self.config.auto_check_follow_status)

        social_form.addRow("Pixiv 会话:", pixiv_panel)
        social_form.addRow("X (Twitter):", x_panel)
        social_form.addRow("", self.chk_auto_check_follow)
        self._refresh_social_account_status_labels()
        layout.addWidget(social_box)

        btn_save_cfg = QPushButton("💾 保存设置")
        btn_save_cfg.setObjectName("primaryBtn")
        btn_save_cfg.clicked.connect(self._save_settings_from_ui)
        layout.addWidget(btn_save_cfg, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addStretch(1)
        scroll.setWidget(page)
        return scroll

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setSpacing(8)

        self.history_search_edit = QLineEdit()
        self.history_search_edit.setPlaceholderText("搜索全部历史（文件名 / 画师 / 作品 / PID / 作者ID / 链接）...")
        self.history_search_edit.returnPressed.connect(lambda: self._refresh_history_items(force_global=True))

        self.history_tier_combo = QComboBox()
        self.history_tier_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.history_tier_combo.setMinimumContentsLength(8)
        for label, tier_key in [
            ("全部级别", "ALL"),
            ("🟢 已确定来源", "MATCHED"),
            ("🟡 疑似待裁决", "AMBIGUOUS"),
            ("🔴 未找到", "UNMATCHED"),
            ("🤖 本地AI图", "AI_LOCAL"),
        ]:
            self.history_tier_combo.addItem(label, tier_key)
        self.history_tier_combo.currentIndexChanged.connect(lambda *_: self._refresh_history_items())

        self.chk_history_starred_only = _ContrastCheckBox("⭐ 仅看星标/收藏")
        self.chk_history_starred_only.toggled.connect(lambda *_: self._refresh_history_runs())

        self.btn_history_search = QPushButton("🔍 搜全库历史")
        self.btn_history_search.clicked.connect(lambda: self._refresh_history_items(force_global=True))
        self.btn_history_refresh = QPushButton("🔄 刷新")
        self.btn_history_refresh.clicked.connect(self._refresh_history_runs)

        search_row = QHBoxLayout()
        search_row.setSpacing(8)
        search_row.addWidget(self.history_search_edit, 1)
        search_row.addWidget(
            make_flow_row(
                [self.history_tier_combo, self.chk_history_starred_only, self.btn_history_search, self.btn_history_refresh],
                h_spacing=6,
                v_spacing=6,
            )
        )
        layout.addLayout(search_row)

        splitter = QSplitter(Qt.Orientation.Vertical)

        runs_panel = QWidget()
        runs_layout = QVBoxLayout(runs_panel)
        runs_layout.setContentsMargins(0, 0, 0, 0)
        runs_layout.setSpacing(6)
        self.btn_history_load_run = QPushButton("📂 加载到审阅页（无需重扫）")
        self.btn_history_load_run.setObjectName("primaryBtn")
        self.btn_history_load_run.clicked.connect(self._load_selected_history_run)
        self.btn_history_resume_run = QPushButton("▶ 继续未完成项")
        self.btn_history_resume_run.clicked.connect(self._resume_selected_history_run)
        self.btn_history_star_run = QPushButton("⭐ 星标/取消")
        self.btn_history_star_run.clicked.connect(self._toggle_selected_history_run_star)
        self.btn_history_rename_run = QPushButton("✏️ 备注")
        self.btn_history_rename_run.clicked.connect(self._rename_selected_history_run)
        self.btn_history_delete_run = QPushButton("🗑 删除选中批次")
        self.btn_history_delete_run.clicked.connect(self._delete_selected_history_run)
        self.history_runs_count_label = QLabel("共 0 批次 (⭐0) · 0 条记录 · 0 条缓存")
        self.history_runs_count_label.setObjectName("mutedLabel")
        self.history_runs_count_label.setWordWrap(True)
        runs_layout.addWidget(
            make_flow_row(
                [
                    self.btn_history_load_run,
                    self.btn_history_resume_run,
                    self.btn_history_star_run,
                    self.btn_history_rename_run,
                    self.btn_history_delete_run,
                    self.history_runs_count_label,
                ],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.history_runs_table = QTableWidget(0, 9)
        self.history_runs_table.setMinimumHeight(70)
        self.history_runs_table.setHorizontalHeaderLabels(
            ["⭐", "更新时间", "备注 / 输入路径", "状态", "进度", "已确定", "疑似", "未找到", "批次ID"]
        )
        self.history_runs_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_runs_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.history_runs_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_runs_table.setAlternatingRowColors(True)
        self.history_runs_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_runs_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_runs_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_runs_table.setWordWrap(False)
        runs_header = self.history_runs_table.horizontalHeader()
        runs_header.setStretchLastSection(False)
        for idx, w in enumerate([36, 132, 340, 76, 86, 62, 58, 62, 116]):
            runs_header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
            self.history_runs_table.setColumnWidth(idx, w)
        self.history_runs_table.itemSelectionChanged.connect(self._on_history_run_selected)
        self.history_runs_table.cellDoubleClicked.connect(lambda *_: self._load_selected_history_run())
        runs_layout.addWidget(self.history_runs_table, 1)
        splitter.addWidget(runs_panel)

        items_panel = QWidget()
        items_layout = QVBoxLayout(items_panel)
        items_layout.setContentsMargins(0, 0, 0, 0)
        items_layout.setSpacing(6)
        self.btn_history_open_item = QPushButton("👁 在审阅页查看此图")
        self.btn_history_open_item.clicked.connect(self._open_selected_history_item)
        self.btn_history_load_items_to_review = QPushButton("📋 载入当前列表到审阅页")
        self.btn_history_load_items_to_review.clicked.connect(self._load_history_items_to_review)
        self.btn_history_star_item = QPushButton("⭐ 收藏/取消")
        self.btn_history_star_item.clicked.connect(self._toggle_selected_history_items_star)
        self.btn_history_delete_items = QPushButton("🗑 删除选中条目")
        self.btn_history_delete_items.clicked.connect(self._delete_selected_history_items)
        self.btn_history_export = QPushButton("📤 导出清单")
        self.btn_history_export.clicked.connect(self._export_history_items)
        self.history_items_count_label = QLabel("显示 0 条历史图片记录")
        self.history_items_count_label.setObjectName("mutedLabel")
        self.history_items_count_label.setWordWrap(True)
        items_layout.addWidget(
            make_flow_row(
                [
                    self.btn_history_open_item,
                    self.btn_history_load_items_to_review,
                    self.btn_history_star_item,
                    self.btn_history_delete_items,
                    self.btn_history_export,
                    self.history_items_count_label,
                ],
                h_spacing=6,
                v_spacing=6,
            )
        )

        self.history_items_table = QTableWidget(0, 8)
        self.history_items_table.setMinimumHeight(70)
        self.history_items_table.setHorizontalHeaderLabels(
            ["⭐", "文件名", "分级", "最佳引擎", "画师", "PID / 作者ID", "原出处", "所属批次"]
        )
        self.history_items_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.history_items_table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.history_items_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.history_items_table.setAlternatingRowColors(True)
        self.history_items_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.history_items_table.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_items_table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.history_items_table.setWordWrap(False)
        items_header = self.history_items_table.horizontalHeader()
        items_header.setStretchLastSection(False)
        for idx, w in enumerate([36, 175, 92, 102, 124, 140, 275, 90]):
            items_header.setSectionResizeMode(idx, QHeaderView.ResizeMode.Interactive)
            self.history_items_table.setColumnWidth(idx, w)
        self.history_items_table.cellDoubleClicked.connect(lambda *_: self._open_selected_history_item())
        items_layout.addWidget(self.history_items_table, 1)
        splitter.addWidget(items_panel)

        splitter.setSizes([250, 390])
        layout.addWidget(splitter, 1)

        maint_lbl = QLabel("历史库维护:")
        maint_lbl.setObjectName("mutedLabel")
        self.btn_history_prune_missing = QPushButton("🧼 清理失效路径")
        self.btn_history_prune_missing.clicked.connect(self._prune_missing_history_files)
        self.btn_history_clear_cache = QPushButton("🗄 清空识图缓存")
        self.btn_history_clear_cache.clicked.connect(self._clear_image_cache)
        self.btn_history_clear_unstarred = QPushButton("🧹 清理未星标")
        self.btn_history_clear_unstarred.clicked.connect(self._clear_unstarred_history_runs)
        self.btn_history_clear_all = QPushButton("🗑 清空全部历史")
        self.btn_history_clear_all.clicked.connect(self._clear_all_history_runs)
        layout.addWidget(
            make_flow_row(
                [
                    maint_lbl,
                    self.btn_history_prune_missing,
                    self.btn_history_clear_cache,
                    self.btn_history_clear_unstarred,
                    self.btn_history_clear_all,
                ],
                h_spacing=8,
                v_spacing=6,
            )
        )
        return page

    def _on_main_tab_changed(self, idx: int) -> None:
        if idx == 3:
            self._refresh_history_runs()

    @staticmethod
    def _format_ts(ts: int) -> str:
        if not ts or ts <= 0:
            return "-"
        try:
            return datetime.fromtimestamp(int(ts)).strftime("%Y-%m-%d %H:%M")
        except (ValueError, OSError, OverflowError):
            return "-"

    def _selected_history_run_ids(self) -> list[str]:
        rids: list[str] = []
        model = self.history_runs_table.selectionModel()
        if model is not None:
            for idx in model.selectedRows():
                cell = self.history_runs_table.item(idx.row(), 0)
                rid = str(cell.data(Qt.ItemDataRole.UserRole) or "") if cell is not None else ""
                if rid and rid not in rids:
                    rids.append(rid)
        if not rids:
            for cell in self.history_runs_table.selectedItems():
                rid = str(cell.data(Qt.ItemDataRole.UserRole) or "")
                if rid and rid not in rids:
                    rids.append(rid)
        return rids

    def _selected_history_run_id(self) -> str:
        rids = self._selected_history_run_ids()
        return rids[0] if rids else ""

    def _selected_history_item_keys(self) -> list[tuple[str, str]]:
        pairs: list[tuple[str, str]] = []
        model = self.history_items_table.selectionModel()
        if model is not None:
            for idx in model.selectedRows():
                cell = self.history_items_table.item(idx.row(), 0)
                payload = cell.data(Qt.ItemDataRole.UserRole) if cell is not None else None
                if isinstance(payload, tuple) and len(payload) == 2:
                    pair = (str(payload[0]), str(payload[1]))
                    if pair[0] and pair[1] and pair not in pairs:
                        pairs.append(pair)
        if not pairs:
            for cell in self.history_items_table.selectedItems():
                payload = cell.data(Qt.ItemDataRole.UserRole)
                if isinstance(payload, tuple) and len(payload) == 2:
                    pair = (str(payload[0]), str(payload[1]))
                    if pair[0] and pair[1] and pair not in pairs:
                        pairs.append(pair)
        return pairs

    def _on_history_run_selected(self) -> None:
        if not self.history_search_edit.text().strip():
            self._refresh_history_items(force_global=False)

    def _refresh_history_runs(self) -> None:
        prev_run_id = self._selected_history_run_id()
        starred_only = self.chk_history_starred_only.isChecked() if hasattr(self, "chk_history_starred_only") else False
        store = PcTracerStore(self.config.db_path)
        try:
            runs = store.list_runs_with_stats(limit=50, starred_only=starred_only)
            summary = store.get_history_summary()
        finally:
            store.close()
        self._history_runs_cache = runs

        status_map = {
            "completed": "已完成",
            "running": "进行中",
            "paused": "已暂停",
            "cancelled": "已取消",
        }
        self.history_runs_table.blockSignals(True)
        self.history_runs_table.setRowCount(len(runs))
        restore_row = 0 if runs else -1
        for r_idx, r in enumerate(runs):
            rid = str(r.get("run_id") or "")
            if prev_run_id and rid == prev_run_id:
                restore_row = r_idx
            total = int(r.get("total_count") or 0)
            done = int(r.get("done_count") or 0)
            note = str(r.get("note") or "").strip()
            in_sum = str(r.get("input_summary") or "-")
            disp_path = f"[{note}] {in_sum}" if note else in_sum
            vals = [
                "⭐" if r.get("starred") else "",
                self._format_ts(int(r.get("updated_at") or 0)),
                disp_path,
                status_map.get(str(r.get("status") or ""), str(r.get("status") or "-")),
                f"{done}/{total}",
                str(int(r.get("matched_count") or 0)),
                str(int(r.get("ambiguous_count") or 0)),
                str(int(r.get("unmatched_count") or 0)),
                rid,
            ]
            for c_idx, text in enumerate(vals):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.ItemDataRole.UserRole, rid)
                cell.setToolTip(in_sum if c_idx == 2 else text)
                self.history_runs_table.setItem(r_idx, c_idx, cell)
        if restore_row >= 0:
            self.history_runs_table.selectRow(restore_row)
        self.history_runs_table.blockSignals(False)
        self.history_runs_count_label.setText(
            f"共 {summary['run_count']} 批次 (⭐{summary['starred_run_count']}) · "
            f"{summary['item_count']} 条记录 · {summary['cache_count']} 条缓存"
        )
        self._refresh_history_items(force_global=bool(self.history_search_edit.text().strip()))

    def _refresh_history_items(self, force_global: bool = False) -> None:
        query = self.history_search_edit.text().strip()
        tier = str(self.history_tier_combo.currentData() or "ALL")
        starred_only = self.chk_history_starred_only.isChecked() if hasattr(self, "chk_history_starred_only") else False
        selected_run_id = self._selected_history_run_id()
        target_run_id = None if (force_global or query or starred_only) else (selected_run_id or None)

        store = PcTracerStore(self.config.db_path)
        try:
            items = store.search_history_items(
                query=query,
                tier=tier,
                run_id=target_run_id,
                starred_only=starred_only,
                limit=300,
            )
        finally:
            store.close()
        self._history_items_cache = items

        self.history_items_table.setRowCount(len(items))
        for r_idx, it in enumerate(items):
            scored = it.scored or {}
            clue = it.filename_clue or {}
            tier_val = str(scored.get("tier") or ("PENDING" if it.status == "pending" else "UNMATCHED"))
            pid = str(scored.get("best_pid") or clue.get("pid") or "").strip()
            aid = str(scored.get("best_author_id") or clue.get("author_id") or "").strip()
            id_bits = []
            if pid:
                id_bits.append(f"PID:{pid}")
            if aid:
                id_bits.append(f"ID:{aid}")
            origin = str(
                scored.get("best_original_source_url")
                or scored.get("best_source_url")
                or clue.get("original_source_url")
                or clue.get("source_url")
                or "-"
            )
            vals = [
                "⭐" if it.starred else "",
                it.file_name,
                tier_val,
                str(scored.get("best_engine") or "-"),
                str(scored.get("best_artist") or clue.get("artist") or "-"),
                " / ".join(id_bits) if id_bits else "-",
                origin,
                it.run_id[:8],
            ]
            for c_idx, text in enumerate(vals):
                cell = QTableWidgetItem(text)
                cell.setData(Qt.ItemDataRole.UserRole, (it.run_id, it.file_path))
                if c_idx == 2:
                    self._style_tier_cell(cell, tier_val)
                cell.setToolTip(text)
                self.history_items_table.setItem(r_idx, c_idx, cell)

        scope_txt = "全库匹配" if (force_global or query or starred_only or not target_run_id) else f"批次 {target_run_id[:8]}"
        self.history_items_count_label.setText(f"{scope_txt}：显示 {len(items)} 条历史图片记录")

    def _load_history_run(
        self,
        run_id: str,
        select_file_path: str | None = None,
        switch_to_results: bool = True,
        select_first: bool = True,
    ) -> bool:
        if not run_id:
            return False
        store = PcTracerStore(self.config.db_path)
        try:
            all_items = store.list_run_items(run_id)
            runs = store.list_runs_with_stats(limit=50)
        finally:
            store.close()
        if not all_items:
            return False

        run_meta = next((r for r in runs if str(r.get("run_id") or "") == run_id), None)
        done_items = [it for it in all_items if it.status == "done"]
        display_items = done_items or all_items

        self.current_run_id = run_id
        self._items_by_path = {it.file_path: it for it in display_items}
        self.current_items = display_items
        self.current_bundle = None

        if run_meta is not None:
            in_sum = str(run_meta.get("input_summary") or "").strip()
            out_dir = str(run_meta.get("output_dir") or "").strip()
            if in_sum:
                self.input_edit.setText(in_sum)
                parsed_paths = [Path(x.strip()) for x in in_sum.split(",") if x.strip() and Path(x.strip()).exists()]
                if parsed_paths:
                    self.input_paths = parsed_paths
            if out_dir:
                self.output_edit.setText(out_dir)

        counts = {"MATCHED": 0, "AMBIGUOUS": 0, "AI_LOCAL": 0, "UNMATCHED": 0}
        for it in done_items:
            t = str((it.scored or {}).get("tier") or "")
            if t in counts:
                counts[t] += 1
        self.progress_bar.setMaximum(max(1, len(all_items)))
        self.progress_bar.setValue(len(done_items))
        self.stats_label.setText(
            f"历史批次 [{run_id[:8]}]: {len(done_items)}/{len(all_items)} | "
            f"🟢{counts['MATCHED']} 🟡{counts['AMBIGUOUS']} 🤖{counts['AI_LOCAL']} 🔴{counts['UNMATCHED']}"
        )

        if select_file_path:
            target_it = self._items_by_path.get(select_file_path)
            if target_it is not None and self.current_filter != "ALL":
                if (target_it.scored or {}).get("tier") != self.current_filter:
                    self.current_filter = "ALL"
                    for k, btn in self.filter_buttons.items():
                        btn.setChecked(k == "ALL")

        self._reload_table()
        self._on_preset_changed()

        selected_ok = False
        if select_file_path:
            for r_idx in range(self.table.rowCount()):
                cell = self.table.item(r_idx, 0)
                if cell is not None and cell.data(Qt.ItemDataRole.UserRole) == select_file_path:
                    self.table.selectRow(r_idx)
                    self._on_table_selection_changed()
                    selected_ok = True
                    break
        if not selected_ok and select_first and self.table.rowCount() > 0:
            self.table.selectRow(0)
            self._on_table_selection_changed()

        if switch_to_results:
            self.tabs.setCurrentIndex(0)
        self._show_notice(
            f"📂 已加载历史批次 [{run_id[:8]}]（共 {len(display_items)} 条已扫结果，无需重新扫描）",
            "success",
        )
        return True

    def _load_selected_history_run(self) -> None:
        rid = self._selected_history_run_id()
        if not rid:
            QMessageBox.information(self, "请先选择批次", "请先在上方历史批次列表中选择一条记录。")
            return
        self._load_history_run(rid, switch_to_results=True, select_first=True)

    def _open_selected_history_item(self) -> None:
        sel = self.history_items_table.selectedItems()
        if not sel:
            QMessageBox.information(self, "请先选择图片", "请先在下方历史图片列表中选择一条记录。")
            return
        payload = sel[0].data(Qt.ItemDataRole.UserRole)
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        rid, file_path = payload
        self._load_history_run(str(rid), select_file_path=str(file_path), switch_to_results=True, select_first=True)

    def _load_history_items_to_review(self) -> None:
        if not self._history_items_cache:
            QMessageBox.information(self, "暂无历史记录", "当前列表为空，请先选择历史批次或搜索关键词。")
            return
        unique_items: list[StoredBatchItem] = []
        seen: set[str] = set()
        for it in self._history_items_cache:
            if it.file_path not in seen:
                seen.add(it.file_path)
                unique_items.append(it)
        self.current_items = unique_items
        self._items_by_path = {it.file_path: it for it in unique_items}
        self.current_bundle = None
        self.current_filter = "ALL"
        for k, btn in self.filter_buttons.items():
            btn.setChecked(k == "ALL")
        self._reload_table()
        if self.table.rowCount() > 0:
            self.table.selectRow(0)
            self._on_table_selection_changed()
        self.tabs.setCurrentIndex(0)
        self._show_notice(f"📋 已载入 {len(unique_items)} 条历史图片记录到审阅页（无需重扫）", "success")

    def _resume_selected_history_run(self) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            QMessageBox.information(self, "任务运行中", "当前已有批量任务正在运行，请先暂停或等待完成。")
            return
        rid = self._selected_history_run_id()
        if not rid:
            QMessageBox.information(self, "请先选择批次", "请先在上方历史批次列表中选择一条记录。")
            return
        run_meta = next((r for r in self._history_runs_cache if str(r.get("run_id") or "") == rid), None)
        out_dir = self._resolved_output_dir()
        if run_meta is not None:
            in_sum = str(run_meta.get("input_summary") or "").strip()
            out_str = str(run_meta.get("output_dir") or "").strip()
            if in_sum:
                self.input_edit.setText(in_sum)
                parsed = [Path(x.strip()) for x in in_sum.split(",") if x.strip() and Path(x.strip()).exists()]
                if parsed:
                    self.input_paths = parsed
            if out_str:
                self.output_edit.setText(out_str)
                out_dir = Path(out_str).resolve()
        self._sync_settings_to_config(include_orca=False)
        self.tabs.setCurrentIndex(0)
        self._launch_batch_worker(
            out_dir=out_dir,
            resume_run_id=rid,
            rerun_unresolved_only=False,
            initial_status=f"正在继续历史批次 [{rid[:8]}] 未完成项...",
        )

    def _delete_selected_history_run(self) -> None:
        rids = self._selected_history_run_ids()
        if not rids:
            QMessageBox.information(self, "请先选择批次", "请先在上方历史批次列表中选择一条或多条记录。")
            return
        ans = QMessageBox.question(
            self,
            "确认删除历史批次",
            f"确定要删除选中的 {len(rids)} 个历史批次记录吗？\n（仅删除历史数据库记录，不会删除磁盘上的原图文件）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            deleted = store.delete_runs(rids)
        finally:
            store.close()
        if self.current_run_id in rids:
            self.current_run_id = ""
        self._refresh_history_runs()
        if deleted:
            self._show_notice(f"🗑 已删除 {deleted} 个历史批次（原图文件未改动）", "info")

    def _toggle_selected_history_run_star(self) -> None:
        rids = self._selected_history_run_ids()
        if not rids:
            QMessageBox.information(self, "请先选择批次", "请先在上方历史批次列表中选择一条或多条记录。")
            return
        starred_by_rid = {str(r.get("run_id") or ""): bool(r.get("starred")) for r in self._history_runs_cache}
        target_star = not all(starred_by_rid.get(r, False) for r in rids)
        store = PcTracerStore(self.config.db_path)
        try:
            for rid in rids:
                store.set_run_starred(rid, target_star)
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(
            f"{'⭐ 已星标' if target_star else '☆ 已取消星标'} {len(rids)} 个历史批次",
            "success",
        )

    def _rename_selected_history_run(self) -> None:
        rid = self._selected_history_run_id()
        if not rid:
            QMessageBox.information(self, "请先选择批次", "请先在上方历史批次列表中选择一条记录。")
            return
        cur_meta = next((r for r in self._history_runs_cache if str(r.get("run_id") or "") == rid), {})
        cur_note = str(cur_meta.get("note") or "")
        new_note, ok = QInputDialog.getText(
            self,
            "编辑批次备注",
            f"为历史批次 [{rid[:8]}] 设置备注名（留空可清除备注）：",
            text=cur_note,
        )
        if not ok:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            store.set_run_note(rid, new_note)
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(
            f"✏️ 已更新批次 [{rid[:8]}] 备注" if new_note.strip() else f"✏️ 已清除批次 [{rid[:8]}] 备注",
            "info",
        )

    def _toggle_selected_history_items_star(self) -> None:
        pairs = self._selected_history_item_keys()
        if not pairs:
            QMessageBox.information(self, "请先选择图片", "请先在下方历史图片列表中选择一条或多条记录。")
            return
        starred_map = {(it.run_id, it.file_path): bool(it.starred) for it in self._history_items_cache}
        target_star = not all(starred_map.get(p, False) for p in pairs)
        store = PcTracerStore(self.config.db_path)
        try:
            for rid, fp in pairs:
                store.set_item_starred(rid, fp, target_star)
        finally:
            store.close()
        self._refresh_history_items(force_global=bool(self.history_search_edit.text().strip()))
        self._show_notice(
            f"{'⭐ 已收藏' if target_star else '☆ 已取消收藏'} {len(pairs)} 条图片记录",
            "success",
        )

    def _delete_selected_history_items(self) -> None:
        pairs = self._selected_history_item_keys()
        if not pairs:
            QMessageBox.information(self, "请先选择图片", "请先在下方历史图片列表中选择一条或多条记录。")
            return
        ans = QMessageBox.question(
            self,
            "确认删除图片历史记录",
            f"确定要从历史库删除选中的 {len(pairs)} 条图片记录吗？\n（仅删除数据库记录，不会删除磁盘上的原图文件）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            deleted = store.delete_history_items(pairs)
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(f"🗑 已删除 {deleted} 条图片历史记录（原图文件未改动）", "info")

    def _clear_unstarred_history_runs(self) -> None:
        ans = QMessageBox.question(
            self,
            "确认清理未星标历史",
            "确定要删除所有未标⭐的历史批次记录吗？\n（已星标⭐批次与磁盘原图均会保留）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            removed = store.clear_unstarred_runs()
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(f"🧹 已清理 {removed} 个未星标历史批次（已保留⭐星标批次）", "info")

    def _prune_missing_history_files(self) -> None:
        store = PcTracerStore(self.config.db_path)
        try:
            dead_count = store.count_missing_files()
        finally:
            store.close()
        if dead_count <= 0:
            QMessageBox.information(self, "无需清理", "当前历史记录中的图片路径均有效，未发现失效条目。")
            return
        ans = QMessageBox.question(
            self,
            "确认清理失效路径",
            f"检测到 {dead_count} 条历史记录的原图文件已从磁盘移除或移动。\n确定清理这些失效历史记录吗？",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            pruned = store.prune_missing_files()
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(f"🧼 已清理 {pruned} 条失效路径历史记录", "info")

    def _clear_image_cache(self) -> None:
        ans = QMessageBox.question(
            self,
            "确认清空识图缓存",
            "确定要清空跨批次感知哈希/识图缓存（image_cache）吗？\n（已扫批次记录与磁盘原图不变，下次遇到相同图片将重新联网查询）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            cleared = store.clear_image_cache()
        finally:
            store.close()
        self._refresh_history_runs()
        self._show_notice(f"🗄 已清空 {cleared} 条跨批次识图缓存", "info")

    def _export_history_items(self) -> None:
        items = list(self._history_items_cache)
        if not items:
            QMessageBox.information(self, "暂无可导出记录", "当前历史图片列表为空，请先选择历史批次或搜索关键词。")
            return
        dest_str, _ = QFileDialog.getSaveFileName(
            self,
            "导出历史溯源清单",
            str(APP_DIR / "history_export.csv"),
            "CSV 表格 (*.csv);;JSON 数据 (*.json)",
        )
        if not dest_str:
            return
        count = export_history_items_to_file(items, Path(dest_str))
        self._show_notice(f"📤 已导出 {count} 条历史记录至 {Path(dest_str).name}", "success")

    def _clear_all_history_runs(self) -> None:
        ans = QMessageBox.question(
            self,
            "确认清空全部历史",
            "确定要清空所有历史批次记录吗？\n（仅清理历史记录，不会删除磁盘上的原图文件，此操作不可撤销）",
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        store = PcTracerStore(self.config.db_path)
        try:
            removed = store.clear_all_runs()
        finally:
            store.close()
        self.current_run_id = ""
        self._refresh_history_runs()
        self._show_notice(f"🧹 已清空 {removed} 条历史批次记录（原图文件未改动）", "info")

    # Drag & drop handlers
    def dragEnterEvent(self, event: QDragEnterEvent) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent) -> None:
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        if paths:
            self._set_inputs(paths)

    def _pick_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择图片文件夹")
        if folder:
            self._set_inputs([Path(folder)])

    def _pick_files(self) -> None:
        files, _ = QFileDialog.getOpenFileNames(
            self,
            "选择图片文件",
            "",
            "Images (*.png *.jpg *.jpeg *.webp *.bmp *.gif)",
        )
        if files:
            self._set_inputs([Path(f) for f in files])

    def _pick_output_dir(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "选择归档输出目录")
        if folder:
            self.output_edit.setText(folder)

    def _set_inputs(self, paths: list[Path]) -> None:
        self.input_paths = [p.resolve() for p in paths]
        self.input_edit.setText("; ".join(str(p) for p in self.input_paths))
        if not self.output_edit.text().strip() and self.input_paths:
            first = self.input_paths[0]
            base = first if first.is_dir() else first.parent
            self.output_edit.setText(str(base / "_acg_tracer_output"))
        self._on_preset_changed()

    def _resolved_output_dir(self) -> Path:
        txt = self.output_edit.text().strip()
        if txt:
            return Path(txt).resolve()
        if self.input_paths:
            first = self.input_paths[0]
            base = first if first.is_dir() else first.parent
            return base / "_acg_tracer_output"
        return Path.cwd() / "_acg_tracer_output"

    def _focus_saucenao_keys_tab(self) -> None:
        self.tabs.setCurrentIndex(2)
        self.saucenao_keys_edit.setFocus()

    def _open_saucenao_api_page(self) -> None:
        QDesktopServices.openUrl(QUrl(SAUCENAO_API_PAGE_URL))

    def _open_saucenao_account_page(self) -> None:
        QDesktopServices.openUrl(QUrl(SAUCENAO_ACCOUNT_URL))

    def _update_saucenao_key_count(self) -> None:
        keys = parse_api_keys(self.saucenao_keys_edit.toPlainText())
        if keys:
            self.saucenao_key_count_label.setText(
                f"已配置 {len(keys)} 个 API Key（约 {len(keys) * 100} 次/天，额度耗尽自动轮换）"
            )
        else:
            self.saucenao_key_count_label.setText(
                "未填写 API Key（将使用当前出口 IP 匿名额度；可点下方按钮到浏览器获取免费 Key）"
            )

    def _sync_settings_to_config(self, include_orca: bool = False) -> None:
        keys = parse_api_keys(self.saucenao_keys_edit.toPlainText())
        self.config.proxy_url = self.proxy_edit.text().strip()
        self.config.saucenao_api_keys = keys
        self.config.saucenao_api_key = keys[0] if keys else ""
        self.config.ehentai_cookies = self.ehentai_cookies_edit.text().strip()
        self.config.max_concurrency = int(self.concurrency_spin.value())
        self.config.skip_reverse_search_on_filename_match = self.chk_fn_skip.isChecked()
        self.config.enrich_filename_metadata = self.chk_fn_enrich.isChecked()
        self.config.enable_thumbnail_dhash_verify = self.chk_thumb_verify.isChecked()
        self.config.write_metadata_on_organize = self.chk_write_meta.isChecked()
        self.config.saucenao_auto_pause_on_rate_limit = self.chk_saucenao_auto_pause.isChecked()
        self.config.enabled_fast_engines = [k for k, cb in self.fast_engine_checks.items() if cb.isChecked()]
        self.config.enable_browser_fallback = self.chk_browser_fallback.isChecked()
        self.config.enabled_browser_engines = [k for k, cb in self.browser_engine_checks.items() if cb.isChecked()]
        self.config.browser_headless = self.chk_headless.isChecked()
        self.config.prefer_existing_cdp = self.chk_prefer_existing_cdp.isChecked()
        self.config.cdp_endpoint_url = self.cdp_endpoint_edit.text().strip()
        self.config.use_system_chrome = self.chk_use_system_chrome.isChecked()
        self.config.browser_executable = self.browser_exe_edit.text().strip()
        self.config.chrome_profile_dir = self.chrome_profile_edit.text().strip()
        self.config.pixiv_phpsessid = normalize_pixiv_phpsessid(self.pixiv_sess_edit.text())
        self.config.auto_check_follow_status = self.chk_auto_check_follow.isChecked()
        if hasattr(self, "theme_combo"):
            self.config.theme_mode = str(self.theme_combo.currentData() or self._theme_mode)
        if include_orca:
            self.config.organize_mode = str(self.mode_combo.currentData() or "copy")
            self.config.default_output_dir = self.output_edit.text().strip()
            self.config.orca_default_agent = str(self.orca_agent_combo.currentData() or "")
            self.config.orca_default_model = self.orca_model_edit.text().strip()
            self.config.orca_default_effort = str(self.orca_effort_combo.currentData() or "")
            self.config.orca_default_surface = str(self.orca_surface_combo.currentData() or "auto")
            self.config.orca_focus_on_launch = self.chk_orca_focus.isChecked()

    def _save_settings_from_ui(self) -> None:
        self._sync_settings_to_config(include_orca=True)
        self._persist_config()
        target = self._config_path or DEFAULT_CONFIG_PATH
        QMessageBox.information(self, "设置已保存", f"配置已保存至 {target}")

    def _dismiss_quota_alert(self) -> None:
        if self._saucenao_exhausted_in_run:
            self._alert_dismissed_state = "exhausted"
        else:
            self._alert_dismissed_state = "paused"
        self.quota_alert_banner.hide()

    def _sync_saucenao_toggle_buttons(self) -> None:
        self.btn_toggle_saucenao.blockSignals(True)
        self.btn_toggle_saucenao.setChecked(self._saucenao_manual_paused)
        self.btn_toggle_saucenao.setText("▶ 恢复 SauceNAO" if self._saucenao_manual_paused else "⏸ 停用 SauceNAO")
        self.btn_toggle_saucenao.blockSignals(False)
        if self._saucenao_exhausted_in_run:
            self.btn_banner_toggle_saucenao.hide()
        else:
            self.btn_banner_toggle_saucenao.setText("恢复启用 SauceNAO" if self._saucenao_manual_paused else "本批停用 SauceNAO")
            self.btn_banner_toggle_saucenao.show()

    def _toggle_saucenao_pause(self) -> None:
        self._saucenao_manual_paused = not self._saucenao_manual_paused
        self._alert_dismissed_state = ""
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.set_saucenao_paused(self._saucenao_manual_paused)
        self._sync_saucenao_toggle_buttons()
        if self._saucenao_manual_paused:
            self.quota_alert_label.setText("⏸ 已手动停用本批 SauceNAO，其余引擎继续加速运行（可随时点恢复）。")
            self.quota_alert_banner.show()
        elif not self._saucenao_exhausted_in_run:
            self.quota_alert_banner.hide()

    def _on_human_verify_requested(self, site_name: str, message: str) -> None:
        self.human_verify_label.setText(f"🔐 {message}")
        self.human_verify_banner.show()
        self._show_notice(f"🔐 等待人工验证 [{site_name}]：请在弹出的浏览器窗口完成验证", "warn")
        QApplication.beep()
        QApplication.alert(self)

    def _on_human_verify_resolved(self, site_name: str) -> None:
        self.human_verify_banner.hide()
        self._show_notice(f"✅ {site_name} 人机验证已通过，正在自动继续查图...", "success")

    def _on_verify_continue(self) -> None:
        self.human_verify_banner.hide()
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.resolve_human_verify(True)
        if self._single_ascii2d_worker is not None and self._single_ascii2d_worker.isRunning():
            self._single_ascii2d_worker.resolve_human_verify(True)

    def _on_verify_skip(self) -> None:
        self.human_verify_banner.hide()
        if self._batch_worker is not None and self._batch_worker.isRunning():
            self._batch_worker.resolve_human_verify(False)
        if self._single_ascii2d_worker is not None and self._single_ascii2d_worker.isRunning():
            self._single_ascii2d_worker.resolve_human_verify(False)

    def _launch_batch_worker(
        self,
        *,
        out_dir: Path,
        resume_run_id: str | None = None,
        rerun_unresolved_only: bool = False,
        initial_status: str = "正在扫描文件夹与计算感知哈希...",
    ) -> None:
        self._saucenao_exhausted_in_run = False
        self._saucenao_manual_paused = False
        self._alert_dismissed_state = ""
        self._items_by_path.clear()
        self.current_items = []
        self.current_bundle = None
        self._reload_table()
        self._sync_saucenao_toggle_buttons()
        self.quota_alert_banner.hide()
        self.human_verify_banner.hide()

        self.btn_start.setEnabled(False)
        self.btn_rerun_unresolved.setEnabled(False)
        self.btn_pause.setEnabled(True)
        self.progress_bar.setValue(0)
        self.stats_label.setText(initial_status)

        self._batch_worker = BatchWorkerThread(
            self.config,
            list(self.input_paths),
            out_dir,
            resume_run_id=resume_run_id,
            rerun_unresolved_only=rerun_unresolved_only,
        )
        self._batch_worker.progress_signal.connect(self._on_batch_progress)
        self._batch_worker.human_verify_signal.connect(self._on_human_verify_requested)
        self._batch_worker.human_verify_resolved_signal.connect(self._on_human_verify_resolved)
        self._batch_worker.finished_signal.connect(self._on_batch_finished)
        self._batch_worker.error_signal.connect(self._on_batch_error)
        self._batch_worker.start()

    def _start_url_download(self, url: str, *, auto_start: bool = True) -> None:
        if self._url_worker is not None and self._url_worker.isRunning():
            self._show_notice("⏳ 正在下载上一张图片链接，请稍候...", "warn")
            return
        self._sync_settings_to_config(include_orca=False)
        cache_dir = APP_DIR / "clipboard_cache"
        self.btn_paste_clipboard.setEnabled(False)
        self.btn_start.setEnabled(False)
        self._show_notice(f"🌐 正在安全拉取图片链接：{url[:90]}", "info")
        self._url_worker = UrlDownloadThread(
            url=url,
            cache_dir=cache_dir,
            proxy_url=self.config.proxy_url,
            auto_start=auto_start,
        )
        self._url_worker.done_signal.connect(self._on_url_download_done)
        self._url_worker.start()

    def _on_url_download_done(self, url: str, saved_path: str, error_msg: str) -> None:
        self.btn_paste_clipboard.setEnabled(True)
        batch_busy = self._batch_worker is not None and self._batch_worker.isRunning()
        self.btn_start.setEnabled(not batch_busy)
        auto_start = bool(self._url_worker.auto_start) if self._url_worker is not None else True
        self._url_worker = None
        if error_msg or not saved_path:
            msg = error_msg or "未知错误"
            self._show_notice(f"⚠️ 图片链接下载失败：{msg}", "error")
            QMessageBox.warning(self, "图片链接下载失败", f"无法从以下链接获取图片：\n{url}\n\n原因：{msg}")
            return
        p = Path(saved_path)
        self._set_inputs([p])
        self._show_notice(f"✅ 已下载图片：{p.name}，准备开始溯源", "success")
        if auto_start and not batch_busy:
            self._start_batch()

    def _start_batch(self) -> None:
        raw_input = self.input_edit.text().strip()
        if raw_input and is_image_url(raw_input):
            self._start_url_download(raw_input, auto_start=True)
            return
        if raw_input and (
            not self.input_paths
            or raw_input != "; ".join(str(p) for p in self.input_paths)
        ):
            self.input_paths = [Path(x.strip()) for x in raw_input.split(";") if x.strip()]
        if not self.input_paths:
            QMessageBox.warning(self, "请先选择图片", "请拖入文件夹/图片、粘贴图片链接后再开始。")
            return

        self._sync_settings_to_config(include_orca=False)
        self.current_run_id = ""
        self._launch_batch_worker(out_dir=self._resolved_output_dir())

    def _rerun_unresolved_batch(self) -> None:
        if self._batch_worker is not None and self._batch_worker.isRunning():
            return
        if not self.input_paths and self.input_edit.text().strip():
            self.input_paths = [Path(x.strip()) for x in self.input_edit.text().split(";") if x.strip()]
        target_run_id = self.current_run_id.strip()
        if not target_run_id and not self.input_paths:
            store = PcTracerStore(self.config.db_path)
            try:
                recent = store.list_recent_runs(limit=1)
            finally:
                store.close()
            if recent:
                target_run_id = str(recent[0].get("run_id") or "")
                in_sum = str(recent[0].get("input_summary") or "").strip()
                out_str = str(recent[0].get("output_dir") or "").strip()
                if in_sum and not self.input_edit.text().strip():
                    self.input_edit.setText(in_sum)
                if out_str and not self.output_edit.text().strip():
                    self.output_edit.setText(out_str)
        if not target_run_id and not self.input_paths:
            QMessageBox.warning(self, "暂无可重跑批次", "请先拖入文件夹或先执行一次批量溯源。")
            return

        self._sync_settings_to_config(include_orca=False)
        self._launch_batch_worker(
            out_dir=self._resolved_output_dir(),
            resume_run_id=target_run_id or None,
            rerun_unresolved_only=True,
            initial_status="正在准备仅重跑疑似/未找到条目...",
        )

    def _pause_batch(self) -> None:
        if self._batch_worker is not None:
            self._batch_worker.request_pause()
            self.btn_pause.setEnabled(False)
            self._show_notice("⏸ 正在保存断点并暂停...", "warn")

    def _on_batch_progress(self, prog: BatchProgress) -> None:
        if prog.run_id:
            self.current_run_id = prog.run_id
        if prog.total > 0:
            self.progress_bar.setMaximum(prog.total)
            self.progress_bar.setValue(prog.completed)
        if prog.updated_items:
            for item in prog.updated_items:
                self._items_by_path[item.file_path] = item
            self.current_items = list(self._items_by_path.values())
            if len(self.current_items) <= 40:
                self._reload_table()
            elif not self._live_refresh_timer.isActive():
                self._live_refresh_timer.start()

        if prog.saucenao_exhausted:
            first_hit = not self._saucenao_exhausted_in_run
            self._saucenao_exhausted_in_run = True
            self._sync_saucenao_toggle_buttons()
            self.quota_alert_label.setText(
                prog.saucenao_alert or "⚠️ SauceNAO 所有可用额度均已用尽，本批次剩余图片已自动由其他引擎接管。"
            )
            if self._alert_dismissed_state != "exhausted":
                self.quota_alert_banner.show()
            if first_hit:
                QApplication.beep()
        elif prog.saucenao_paused:
            self._sync_saucenao_toggle_buttons()
            self.quota_alert_label.setText(
                prog.saucenao_alert or "⏸ SauceNAO 已暂时停用，其余引擎继续运行。"
            )
            if self._alert_dismissed_state != "paused":
                self.quota_alert_banner.show()
        else:
            if self._alert_dismissed_state == "paused":
                self._alert_dismissed_state = ""
            if not self._saucenao_exhausted_in_run and not self._saucenao_manual_paused:
                self.quota_alert_banner.hide()

        alert_note = prog.notice or (prog.saucenao_alert if not (prog.saucenao_exhausted or prog.saucenao_paused) else "")
        cur = f" [{prog.current_file}]" if prog.current_file else ""
        self.stats_label.setText(
            f"{prog.stage}{cur}: {prog.completed}/{prog.total} | 🟢{prog.matched} 🟡{prog.ambiguous} 🤖{prog.ai_local} 🔴{prog.unmatched}"
        )
        if alert_note:
            lvl = "warn" if any(k in alert_note for k in ("验证", "停用", "用尽", "跳过", "失败")) else "info"
            self._show_notice(alert_note, lvl)

    def _on_batch_finished(self, run_id: str, items: list[StoredBatchItem], bundle: BundlePaths) -> None:
        if self._live_refresh_timer.isActive():
            self._live_refresh_timer.stop()
        self.current_run_id = run_id
        self.current_items = items
        self._items_by_path = {it.file_path: it for it in items}
        self.current_bundle = bundle
        self.human_verify_banner.hide()
        self.btn_start.setEnabled(True)
        self.btn_rerun_unresolved.setEnabled(True)
        self.btn_pause.setEnabled(False)
        self._reload_table()
        self._on_preset_changed()
        self._refresh_history_runs()
        suffix = " · ⚠️ SauceNAO 额度已用尽（其余引擎已补全）" if self._saucenao_exhausted_in_run else ""
        self.stats_label.setText(
            f"批处理完成 ({len(items)} 张) · 清单已导出至 {bundle.manifest_path.name}{suffix}"
        )

    def _on_batch_error(self, err: str) -> None:
        if self._live_refresh_timer.isActive():
            self._live_refresh_timer.stop()
        self.human_verify_banner.hide()
        self.btn_start.setEnabled(True)
        self.btn_rerun_unresolved.setEnabled(True)
        self.btn_pause.setEnabled(False)
        QMessageBox.critical(self, "批量处理失败", err)

    def _set_filter(self, key: str) -> None:
        self.current_filter = key
        for k, btn in self.filter_buttons.items():
            btn.setChecked(k == key)
        self._reload_table()

    def _on_sort_combo_changed(self) -> None:
        data = self.sort_combo.currentData()
        if not isinstance(data, tuple) or len(data) != 2:
            return
        col, order_val = data
        self.sort_column = int(col)
        self.sort_order = Qt.SortOrder(order_val)
        header = self.table.horizontalHeader()
        if self.sort_column >= 0:
            header.setSortIndicator(self.sort_column, self.sort_order)
        else:
            header.setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self._reload_table()

    def _on_table_header_clicked(self, col: int) -> None:
        if self.sort_column == col:
            self.sort_order = (
                Qt.SortOrder.DescendingOrder
                if self.sort_order == Qt.SortOrder.AscendingOrder
                else Qt.SortOrder.AscendingOrder
            )
        else:
            self.sort_column = col
            self.sort_order = (
                Qt.SortOrder.DescendingOrder if col == 3 else Qt.SortOrder.AscendingOrder
            )
        header = self.table.horizontalHeader()
        header.setSortIndicator(self.sort_column, self.sort_order)
        self._sync_sort_combo_from_state()
        self._reload_table()

    def _sync_sort_combo_from_state(self) -> None:
        target = (self.sort_column, int(self.sort_order.value))
        self.sort_combo.blockSignals(True)
        idx = self.sort_combo.findData(target)
        if idx >= 0:
            self.sort_combo.setCurrentIndex(idx)
        self.sort_combo.blockSignals(False)

    def _sort_items(self, rows: list[StoredBatchItem]) -> list[StoredBatchItem]:
        if self.sort_column < 0:
            return rows
        col = self.sort_column
        reverse = self.sort_order == Qt.SortOrder.DescendingOrder
        tier_rank = {"MATCHED": 0, "AMBIGUOUS": 1, "AI_LOCAL": 2, "UNMATCHED": 3}

        def _sim_num(item: StoredBatchItem) -> float | None:
            val = (item.scored or {}).get("best_similarity")
            if val is None:
                return None
            try:
                return float(val)
            except (TypeError, ValueError):
                return None

        def _key(item: StoredBatchItem):
            scored = item.scored or {}
            if col == 0:
                return item.file_name.lower()
            if col == 1:
                rank = tier_rank.get(str(scored.get("tier") or "UNMATCHED"), 9)
                sim = _sim_num(item)
                return (rank, -(sim if sim is not None else -1.0), item.file_name.lower())
            if col == 2:
                return (str(scored.get("best_engine") or "").lower(), item.file_name.lower())
            if col == 3:
                sim = _sim_num(item)
                if reverse:
                    return -1.0 if sim is None else sim
                return (1, 0.0) if sim is None else (0, sim)
            if col == 4:
                return (str(scored.get("best_artist") or "").lower(), item.file_name.lower())
            if col == 5:
                wc = " / ".join(
                    x for x in (scored.get("best_work", ""), scored.get("best_character", "")) if x
                )
                return (wc.lower(), item.file_name.lower())
            return (str(scored.get("reason") or "").lower(), item.file_name.lower())

        return sorted(rows, key=_key, reverse=reverse)

    def _filtered_items(self) -> list[StoredBatchItem]:
        if self.current_filter == "ALL":
            rows = list(self.current_items)
        elif self.current_filter == "FILENAME":
            rows = [
                x
                for x in self.current_items
                if (x.scored or {}).get("best_engine") == "FilenameParser"
                or bool((x.filename_clue or {}).get("matched"))
            ]
        else:
            rows = [x for x in self.current_items if (x.scored or {}).get("tier") == self.current_filter]
        return self._sort_items(rows)

    def _reload_table(self) -> None:
        selected_path: str | None = None
        sel = self.table.selectedItems()
        if sel:
            selected_path = sel[0].data(Qt.ItemDataRole.UserRole)
        v_scroll = self.table.verticalScrollBar().value()
        h_scroll = self.table.horizontalScrollBar().value()

        rows = self._filtered_items()
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        restore_row: int | None = None
        for r_idx, it in enumerate(rows):
            if selected_path is not None and it.file_path == selected_path:
                restore_row = r_idx
            scored = it.scored or {}
            tier = scored.get("tier") or ("PENDING" if it.status == "pending" else "UNMATCHED")
            sim = scored.get("best_similarity")
            sim_str = f"{sim}%" if sim is not None else "-"
            wc = " / ".join(x for x in (scored.get("best_work", ""), scored.get("best_character", "")) if x) or "-"
            vals = [
                it.file_name,
                tier,
                scored.get("best_engine", "") or "-",
                sim_str,
                scored.get("best_artist", "") or "-",
                wc,
                scored.get("reason", "") or "-",
            ]
            for c_idx, val in enumerate(vals):
                text = str(val)
                cell = QTableWidgetItem(text)
                cell.setData(Qt.ItemDataRole.UserRole, it.file_path)
                if c_idx == 1:
                    self._style_tier_cell(cell, str(tier))
                elif c_idx == 3:
                    self._style_sim_cell(cell, sim)
                cell.setToolTip(text)
                self.table.setItem(r_idx, c_idx, cell)
        if restore_row is not None:
            self.table.selectRow(restore_row)
        self.table.blockSignals(False)
        self.table.verticalScrollBar().setValue(v_scroll)
        self.table.horizontalScrollBar().setValue(h_scroll)
        self.table_count_label.setText(f"当前显示: {len(rows)} / {len(self.current_items)} 项")

    def _selected_item(self) -> StoredBatchItem | None:
        sel = self.table.selectedItems()
        if not sel:
            return None
        path = sel[0].data(Qt.ItemDataRole.UserRole)
        return self._items_by_path.get(path) or next((x for x in self.current_items if x.file_path == path), None)

    def _copy_detail_field(self, label: str, value: str) -> None:
        clean = (value or "").strip()
        if not clean:
            return
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(clean)
        self._show_notice(f"✅ 已复制{label}: {clean}", "success")

    def _open_selected_origin(self) -> None:
        if self._sel_origin_url:
            QDesktopServices.openUrl(QUrl(self._sel_origin_url))

    def _on_table_selection_changed(self) -> None:
        it = self._selected_item()
        if it is None:
            return
        self._preview_source_path = it.file_path
        pix = self._load_preview_pixmap(it.file_path)
        if not pix.isNull():
            self.preview_label.setPixmap(pix)
        else:
            self.preview_label.setText("无法预览该图片")

        scored = it.scored or {}
        clue = it.filename_clue or {}

        from core.engines.fast_engines import EngineHit
        from core.scorer import extract_ids_from_hit

        pid = str(scored.get("best_pid") or clue.get("pid") or "").strip()
        author_id = str(scored.get("best_author_id") or clue.get("author_id") or "").strip()
        username = str(scored.get("best_artist") or clue.get("artist") or "").strip()
        origin_url = str(
            scored.get("best_original_source_url")
            or scored.get("best_source_url")
            or clue.get("original_source_url")
            or clue.get("source_url")
            or ""
        ).strip()
        booru_url = str(scored.get("best_booru_url") or "").strip()
        for raw_h in it.engine_hits:
            hp, ha = extract_ids_from_hit(EngineHit.from_dict(raw_h))
            if not pid and hp:
                pid = hp
            if not author_id and ha:
                author_id = ha
            if not origin_url:
                origin_url = str((raw_h.get("extra") or {}).get("original_source_url") or raw_h.get("source_url") or "").strip()

        self._sel_pid = pid
        self._sel_author_id = author_id
        self._sel_username = username
        self._sel_origin_url = origin_url

        self.btn_copy_pid.setEnabled(bool(pid))
        self.btn_copy_pid.setText(f"📋 PID: {pid}" if pid else "📋 复制 PID")
        self.btn_copy_pid.setToolTip(f"一键复制 PID: {pid}" if pid else "暂无可复制的 PID")
        self.btn_copy_author_id.setEnabled(bool(author_id))
        self.btn_copy_author_id.setText(f"📋 作者ID: {author_id}" if author_id else "📋 复制作者ID")
        self.btn_copy_author_id.setToolTip(f"一键复制作者ID: {author_id}" if author_id else "暂无可复制的作者 ID")
        self.btn_copy_username.setEnabled(bool(username))
        self.btn_copy_username.setText(f"📋 用户名: {username[:14]}" if username else "📋 复制用户名")
        self.btn_copy_username.setToolTip(f"一键复制用户名/画师: {username}" if username else "暂无可复制的用户名")
        self.btn_open_origin.setEnabled(bool(origin_url))
        self.btn_open_origin.setToolTip(f"打开原始出处: {origin_url}" if origin_url else "暂无可打开的出处链接")

        self._sel_follow_target = resolve_follow_target_from_item(scored, clue, it.engine_hits)
        self._refresh_social_follow_ui()
        if self._sel_follow_target is not None and self.chk_auto_check_follow.isChecked():
            ck = self._sel_follow_target.get("cache_key") or ""
            plat = self._sel_follow_target.get("platform") or ""
            is_linked = (
                bool(normalize_pixiv_phpsessid(self.pixiv_sess_edit.text()))
                if plat == "pixiv"
                else (self.config.x_account_linked or has_saved_x_profile_session())
            )
            if is_linked and ck and ck not in self._social_follow_cache:
                if plat == "x" and is_cdp_batch_active():
                    self._social_follow_cache[ck] = {"state": "need_interaction", "detail": "批搜占用浏览器中，完成后可点重试检测"}
                    self._refresh_social_follow_ui()
                else:
                    self._launch_social_action("check", self._sel_follow_target)

        is_light = self._theme_mode == "light"
        link_col = "#2E45A8" if is_light else "#9FB0FF"
        ok_col = "#176B46" if is_light else "#6EE7B7"
        err_col = "#B42318" if is_light else "#FCA5A5"
        orig_col = "#1D4ED8" if is_light else "#93C5FD"
        body_col = "#1A1D29" if is_light else "#ECEEF6"

        tier_raw = str(scored.get("tier") or "UNMATCHED").upper()
        tier_label = TIER_DISPLAY_MAP.get(tier_raw, (tier_raw,))[0]
        reason_text = _safe_html_text(scored.get("reason") or "-")
        safe_origin_url = _safe_http_url(origin_url)
        safe_booru_url = _safe_http_url(booru_url)
        lines = [
            f"<html><head><style>body {{ color: {body_col}; }} a {{ color: {link_col}; }}</style></head><body>",
            f"<h3>{_safe_html_text(it.file_name)}</h3>",
            f"<p><b>路径:</b> {_safe_html_text(it.file_path)}<br/>",
            f"<b>尺寸:</b> {it.width}x{it.height} | <b>分级:</b> {_safe_html_text(tier_label)}<br/>",
            f"<b>判定说明:</b> {reason_text}</p>",
        ]
        meta_bits = []
        if pid:
            meta_bits.append(f"<b>PID:</b> {_safe_html_text(pid)}")
        if author_id:
            meta_bits.append(f"<b>作者ID:</b> {_safe_html_text(author_id)}")
        if username:
            meta_bits.append(f"<b>用户名/画师:</b> {_safe_html_text(username)}")
        if meta_bits:
            lines.append(f"<p>{' | '.join(meta_bits)}</p>")
        if safe_origin_url:
            lines.append(f'<p><b>原始出处:</b> <a href="{safe_origin_url}">{safe_origin_url}</a></p>')
        if safe_booru_url and safe_booru_url != safe_origin_url:
            lines.append(f'<p><b>Danbooru 图站页:</b> <a href="{safe_booru_url}">{safe_booru_url}</a></p>')
        if it.ai_local_note:
            lines.append(f"<p><b>本地 AI 元数据:</b> {_safe_html_text(it.ai_local_note)}</p>")
        if clue.get("matched"):
            lines.append(f"<p><b>⚡ 文件名识别:</b> {_safe_html_text(clue.get('note', ''))}</p>")

        lines.append("<h4>全部候选来源:</h4><ul>")
        for h in it.engine_hits:
            extra = h.get("extra") or {}
            orig_hit_url = str(extra.get("original_source_url") or "").strip()
            raw_url = orig_hit_url or h.get("source_url") or h.get("post_url") or ""
            safe_url = _safe_http_url(raw_url)
            sim = f" ({_safe_html_text(h['similarity'])}%)" if h.get("similarity") is not None else ""
            title = _safe_html_text(h.get("title") or h.get("artist") or raw_url or "匹配条目")
            eng_name = _safe_html_text(h.get("engine") or "")
            verify_badge = ""
            if extra.get("thumb_verified"):
                verify_badge = f" <span style='color:{ok_col};'>✓ 视觉一致(dist={_safe_html_text(extra.get('thumb_dhash_dist'))})</span>"
            elif extra.get("visual_rejected"):
                verify_badge = f" <span style='color:{err_col};'>✗ 构图差异大(dist={_safe_html_text(extra.get('thumb_dhash_dist'))})</span>"
            orig_badge = (
                f" <span style='color:{orig_col};'>[提取出处: {_safe_html_text(extra.get('original_platform') or '原帖')}]</span>"
                if orig_hit_url
                else ""
            )
            if safe_url:
                lines.append(f'<li><b>[{eng_name}]</b>{sim}{verify_badge}{orig_badge} {title} — <a href="{safe_url}">{safe_url}</a></li>')
            else:
                lines.append(f'<li><b>[{eng_name}]</b>{sim}{verify_badge} {title}</li>')
        lines.append("</ul></body></html>")
        self.detail_browser.setHtml("\n".join(lines))

    def _override_selected_tier(self, new_tier: str) -> None:
        it = self._selected_item()
        if it is None:
            return
        scored = dict(it.scored or {})
        scored["tier"] = new_tier
        scored["reason"] = f"人工手动调整为 {new_tier}"
        it.scored = scored
        store = PcTracerStore(self.config.db_path)
        try:
            store.save_item_result(self.current_run_id, it.file_path, "done", it.engine_hits, scored)
        finally:
            store.close()
        if self.current_bundle is not None:
            self.current_bundle = generate_handoff_bundle(
                self.current_run_id, self.current_items, self.current_bundle.output_dir
            )
        self._reload_table()
        self._on_table_selection_changed()

    def _on_paste_shortcut(self) -> None:
        fw = QApplication.focusWidget()
        cb = QApplication.clipboard()
        md = cb.mimeData() if cb is not None else None
        if isinstance(fw, (QLineEdit, QPlainTextEdit)) and md is not None and md.hasText() and not md.hasImage():
            fw.paste()
            return
        self._paste_clipboard_image()

    def _paste_clipboard_image(self) -> None:
        cb = QApplication.clipboard()
        if cb is None:
            return
        md = cb.mimeData()
        if md is not None and md.hasImage():
            qimg = cb.image()
            if qimg.isNull():
                QMessageBox.warning(self, "剪贴板为空", "未读取到有效的剪贴板图片。")
                return
            cache_dir = APP_DIR / "clipboard_cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            for stale in sorted(cache_dir.glob("clip_*.png"), key=lambda p: p.stat().st_mtime, reverse=True)[50:]:
                stale.unlink(missing_ok=True)
            clip_path = cache_dir / f"clip_{int(time.time() * 1000)}.png"
            qimg.save(str(clip_path), "PNG")
            self._set_inputs([clip_path])
            if self.btn_start.isEnabled():
                self._start_batch()
            return

        if md is not None and md.hasUrls():
            paths = [Path(u.toLocalFile()) for u in md.urls() if u.isLocalFile() and Path(u.toLocalFile()).exists()]
            if paths:
                self._set_inputs(paths)
                if len(paths) == 1 and paths[0].is_file() and self.btn_start.isEnabled():
                    self._start_batch()
                return

        if md is not None and md.hasText():
            text = md.text().strip()
            if is_image_url(text):
                self.input_edit.setText(text)
                self._start_url_download(text, auto_start=True)
                return

        QMessageBox.information(self, "剪贴板无图片", "请先截图、复制图片文件，或复制 http(s):// 图片链接后再按 Ctrl+V。")

    def _refresh_context_menu_status(self) -> None:
        installed = is_context_menu_installed()
        self.ctx_menu_status_label.setText(
            "状态：🟢 已注册右键菜单（右键图片或文件夹可直接启动溯源）"
            if installed
            else "状态：⚪ 未注册（点击右侧按钮可添加到系统右键菜单）"
        )

    def _refresh_cdp_probe_status(self) -> None:
        if hasattr(self, "cdp_status_label"):
            explicit = self.cdp_endpoint_edit.text().strip() if hasattr(self, "cdp_endpoint_edit") else ""
            self.cdp_status_label.setText(format_cdp_probe_summary(explicit))

    def _pick_browser_executable(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择 Chrome / Edge 可执行文件",
            self.browser_exe_edit.text().strip() or "C:/Program Files/Google/Chrome/Application",
            "浏览器程序 (*.exe);;所有文件 (*.*)",
        )
        if path:
            self.browser_exe_edit.setText(path)

    def _pick_chrome_profile_dir(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self,
            "选择浏览器配置目录（独立的空目录最稳）",
            self.chrome_profile_edit.text().strip() or str(APP_DIR),
        )
        if path:
            self.chrome_profile_edit.setText(path)

    def _on_install_context_menu(self) -> None:
        ok, msg = install_context_menu()
        self._refresh_context_menu_status()
        if ok:
            QMessageBox.information(self, "右键菜单已安装", msg)
        else:
            QMessageBox.warning(self, "安装失败", msg)

    def _on_uninstall_context_menu(self) -> None:
        ok, msg = uninstall_context_menu()
        self._refresh_context_menu_status()
        if ok:
            QMessageBox.information(self, "已移除", msg)
        else:
            QMessageBox.warning(self, "移除失败", msg)

    def _download_selected_hd(self) -> None:
        it = self._selected_item()
        if it is None:
            QMessageBox.information(self, "请先选择图片", "请先在左侧结果列表选中一张图片。")
            return
        if self._hd_worker is not None and self._hd_worker.isRunning():
            QMessageBox.information(self, "正在下载", "当前已有原图下载任务进行中，请稍候。")
            return

        scored = it.scored or {}
        clue = it.filename_clue or {}
        url_pairs: list[tuple[str, str]] = []
        best_url = str(scored.get("best_source_url") or "").strip()
        best_booru = str(scored.get("best_booru_url") or "").strip()
        if best_url:
            url_pairs.append((best_url, best_booru or str(clue.get("post_url") or best_url)))
        if best_booru:
            url_pairs.append((best_booru, best_booru))
        for h in it.engine_hits:
            su = str(h.get("source_url") or "").strip()
            pu = str(h.get("post_url") or (h.get("extra") or {}).get("danbooru_post_url") or su).strip()
            if su or pu:
                url_pairs.append((su, pu))
        if not url_pairs and not clue.get("md5") and not clue.get("pid"):
            QMessageBox.warning(self, "无可用出处链接", "当前图片尚未命中可用于拉取高清原图的出处链接。")
            return

        box = QMessageBox(self)
        box.setWindowTitle("下载高清原图")
        box.setText(f"准备从出处拉取「{it.file_name}」的高清原图：")
        box.setInformativeText("“安全替换原文件”会在原分辨率更低时，先把旧图备份到 _replaced_backup 并生成还原脚本。")
        btn_copy = box.addButton("另存为高清副本", QMessageBox.ButtonRole.AcceptRole)
        btn_replace = box.addButton("安全替换原文件", QMessageBox.ButtonRole.ActionRole)
        box.addButton("取消", QMessageBox.ButtonRole.RejectRole)
        box.exec()
        clicked = box.clickedButton()
        if clicked not in (btn_copy, btn_replace):
            return

        self.btn_download_hd.setEnabled(False)
        self.btn_download_hd.setText("下载原图中...")
        self._hd_worker = HdDownloadThread(
            source_urls=url_pairs,
            md5=str(clue.get("md5") or ""),
            pid=str(clue.get("pid") or ""),
            page_index=clue.get("page_index"),
            local_path=Path(it.file_path),
            dest_dir=self._resolved_output_dir(),
            proxy_url=self.proxy_edit.text().strip(),
            replace_original=(clicked == btn_replace),
            pixiv_phpsessid=normalize_pixiv_phpsessid(self.pixiv_sess_edit.text()),
        )
        self._hd_worker.done_signal.connect(self._on_hd_download_done)
        self._hd_worker.start()

    def _on_hd_download_done(self, res: HdDownloadResult) -> None:
        self.btn_download_hd.setEnabled(True)
        self.btn_download_hd.setText("⬇ 下载高清原图")
        if res.ok:
            QMessageBox.information(self, "高清原图完成", res.message)
        else:
            QMessageBox.warning(self, "未能下载原图", res.message)

    def _refresh_social_account_status_labels(self) -> None:
        sess = normalize_pixiv_phpsessid(self.pixiv_sess_edit.text())
        if sess:
            acc = self.config.pixiv_account_name or "已填写会话"
            self.pixiv_account_status_label.setText(f"🟢 {acc}（仅存于本机）")
        else:
            self.pixiv_account_status_label.setText("⚪ 未登录（仅用于检测关注状态与一键关注）")

        if self.config.x_account_linked or has_saved_x_profile_session():
            self.x_account_status_label.setText("🟢 已保存本机浏览器会话")
        else:
            self.x_account_status_label.setText("⚪ 未登录（点右侧在本地浏览器登录）")

    def _on_verify_pixiv_cookie(self) -> None:
        sess = normalize_pixiv_phpsessid(self.pixiv_sess_edit.text())
        if not sess:
            QMessageBox.warning(self, "请先输入 Cookie", "请粘贴 Pixiv PHPSESSID 或点击「🌐 浏览器登录 Pixiv」。")
            return
        self.pixiv_sess_edit.setText(sess)
        self.btn_pixiv_verify.setEnabled(False)
        self.pixiv_account_status_label.setText("⏳ 正在验证 Pixiv 登录状态...")
        self._launch_social_action(
            "verify",
            {"platform": "pixiv", "cache_key": "__verify_pixiv__"},
            phpsessid=sess,
        )

    def _clear_pixiv_account(self) -> None:
        self.pixiv_sess_edit.setText("")
        self.config.pixiv_phpsessid = ""
        self.config.pixiv_account_name = ""
        self._social_follow_cache = {k: v for k, v in self._social_follow_cache.items() if not k.startswith("pixiv:")}
        self._persist_config()
        self._refresh_social_account_status_labels()
        self._refresh_social_follow_ui()

    def _clear_x_account(self) -> None:
        clear_x_profile_session()
        self.config.x_account_linked = False
        self._social_follow_cache = {k: v for k, v in self._social_follow_cache.items() if not k.startswith("x:")}
        self._persist_config()
        self._refresh_social_account_status_labels()
        self._refresh_social_follow_ui()

    def _start_social_browser_login(self, platform: str) -> None:
        if self._social_login_worker is not None and self._social_login_worker.isRunning():
            return
        self._social_login_platform = platform
        self._social_login_wait_event = threading.Event()
        self._social_login_cancel_event = threading.Event()
        self.btn_pixiv_browser_login.setEnabled(False)
        self.btn_x_browser_login.setEnabled(False)
        # Hide both first, then show ONLY the active platform's confirm/cancel buttons
        self.btn_pixiv_login_confirm.hide()
        self.btn_pixiv_login_cancel.hide()
        self.btn_x_login_confirm.hide()
        self.btn_x_login_cancel.hide()
        if platform == "pixiv":
            self.btn_pixiv_login_confirm.setEnabled(True)
            self.btn_pixiv_login_confirm.show()
            self.btn_pixiv_login_cancel.show()
            self.btn_social_login_confirm = self.btn_pixiv_login_confirm
            self.btn_social_login_cancel = self.btn_pixiv_login_cancel
        else:
            self.btn_x_login_confirm.setEnabled(True)
            self.btn_x_login_confirm.show()
            self.btn_x_login_cancel.show()
            self.btn_social_login_confirm = self.btn_x_login_confirm
            self.btn_social_login_cancel = self.btn_x_login_cancel
        label = "Pixiv" if platform == "pixiv" else "X"
        self._show_notice(
            f"🌐 正在复用/打开 {label} 登录页（若已登录将自动提取，否则完成后点击「✅ 我已完成浏览器登录，保存」）",
            "info",
        )
        self._social_login_worker = SocialBrowserLoginThread(
            platform=platform,
            proxy_url=self.proxy_edit.text().strip(),
            wait_event=self._social_login_wait_event,
            cancel_event=self._social_login_cancel_event,
            prefer_existing_cdp=self.chk_prefer_existing_cdp.isChecked(),
            cdp_endpoint_url=self.cdp_endpoint_edit.text().strip(),
            browser_executable=self.browser_exe_edit.text().strip(),
            profile_dir=self.config.resolved_chrome_profile_dir(),
            use_system_chrome=self.chk_use_system_chrome.isChecked(),
        )
        self._social_login_worker.done_signal.connect(self._on_social_browser_login_done)
        self._social_login_worker.start()

    def _confirm_social_browser_login(self) -> None:
        if self._social_login_wait_event is not None:
            self._social_login_wait_event.set()
            self.btn_pixiv_login_confirm.setEnabled(False)
            self.btn_x_login_confirm.setEnabled(False)

    def _cancel_social_browser_login(self) -> None:
        if self._social_login_cancel_event is not None:
            self._social_login_cancel_event.set()

    def _on_social_browser_login_done(self, res: dict[str, Any]) -> None:
        self._social_login_platform = ""
        self.btn_pixiv_browser_login.setEnabled(True)
        self.btn_x_browser_login.setEnabled(True)
        for btn in (
            self.btn_pixiv_login_confirm,
            self.btn_pixiv_login_cancel,
            self.btn_x_login_confirm,
            self.btn_x_login_cancel,
        ):
            btn.setEnabled(True)
            btn.hide()

        if res.get("cancelled"):
            self._show_notice("已取消浏览器登录", "info")
            return
        if not res.get("ok"):
            QMessageBox.warning(self, "登录同步未完成", str(res.get("error") or "未能检测到登录 Cookie"))
            return

        reused = bool(res.get("reused_existing"))
        if res.get("platform") == "pixiv":
            sess = str(res.get("phpsessid") or "")
            name = str(res.get("user_name") or res.get("user_id") or "已登录")
            self.pixiv_sess_edit.setText(sess)
            self.config.pixiv_phpsessid = sess
            self.config.pixiv_account_name = name
            self._social_follow_cache = {k: v for k, v in self._social_follow_cache.items() if not k.startswith("pixiv:")}
            self._persist_config()
            self._refresh_social_account_status_labels()
            self._refresh_social_follow_ui()
            prefix = "已从现有浏览器会话自动提取并连接" if reused else "已连接"
            QMessageBox.information(self, "Pixiv 已联动", f"{prefix} Pixiv 账号：{name}")
        else:
            self.config.x_account_linked = True
            self._social_follow_cache = {k: v for k, v in self._social_follow_cache.items() if not k.startswith("x:")}
            self._persist_config()
            self._refresh_social_account_status_labels()
            self._refresh_social_follow_ui()
            msg = (
                "已从现有浏览器会话直接检测到 X 登录态，现在可检测并直接关注作者。"
                if reused
                else "已保存 X 浏览器会话，现在可检测并直接关注作者。"
            )
            QMessageBox.information(self, "X 已联动", msg)

    def _set_follow_button_state(self, state: str) -> None:
        self.btn_social_follow.setProperty("followState", state)
        self.btn_social_follow.style().unpolish(self.btn_social_follow)
        self.btn_social_follow.style().polish(self.btn_social_follow)

    def _refresh_social_follow_ui(self) -> None:
        target = self._sel_follow_target
        if target is None:
            self.btn_social_follow.setEnabled(False)
            self.btn_social_follow.setText("⭐ 关注作者")
            self._set_follow_button_state("")
            self.social_follow_label.setText("当前条目尚无可直接关注的 Pixiv / X 作者")
            return

        plat = target.get("platform") or ""
        plat_label = "Pixiv" if plat == "pixiv" else "X"
        disp = target.get("display_name") or target.get("account_id") or plat_label
        is_linked = (
            bool(normalize_pixiv_phpsessid(self.pixiv_sess_edit.text()))
            if plat == "pixiv"
            else (self.config.x_account_linked or has_saved_x_profile_session())
        )
        if not is_linked:
            self.btn_social_follow.setEnabled(True)
            self.btn_social_follow.setText(f"🔑 绑定 {plat_label} 账号")
            self._set_follow_button_state("")
            self.social_follow_label.setText(f"识别到 {plat_label} 作者「{disp}」，绑定账号后可直接检测并关注")
            return

        entry = self._social_follow_cache.get(target.get("cache_key") or "")
        st = (entry or {}).get("state") or "idle"
        if st in ("checking", "updating"):
            self.btn_social_follow.setEnabled(False)
            self.btn_social_follow.setText("⏳ 检测中..." if st == "checking" else "⏳ 提交中...")
            self._set_follow_button_state("")
            self.social_follow_label.setText(f"正在查询 {plat_label} 作者「{disp}」...")
        elif st == "following":
            self.btn_social_follow.setEnabled(True)
            self.btn_social_follow.setText(f"✓ 已关注 {plat_label}")
            self._set_follow_button_state("following")
            self.social_follow_label.setText(f"已关注 {plat_label} 作者「{disp}」（再次点击可取消关注）")
        elif st == "not_following":
            self.btn_social_follow.setEnabled(True)
            self.btn_social_follow.setText(f"+ 关注 {plat_label} 作者")
            self._set_follow_button_state("not_following")
            self.social_follow_label.setText(f"尚未关注 {plat_label} 作者「{disp}」")
        elif st in ("need_interaction", "error"):
            self.btn_social_follow.setEnabled(True)
            self.btn_social_follow.setText("🔄 重试关注/检测")
            self._set_follow_button_state("error")
            self.social_follow_label.setText(str((entry or {}).get("detail") or f"检测 {plat_label} 关注失败"))
        else:
            self.btn_social_follow.setEnabled(True)
            self.btn_social_follow.setText(f"🔍 检测 {plat_label} 关注")
            self._set_follow_button_state("")
            self.social_follow_label.setText(f"识别到 {plat_label} 作者「{disp}」，点击检测是否已关注")

    def _launch_social_action(
        self,
        action: str,
        target: dict[str, str],
        *,
        phpsessid: str | None = None,
    ) -> None:
        if self._social_action_worker is not None and self._social_action_worker.isRunning():
            return
        ck = str(target.get("cache_key") or "")
        if action in ("check", "follow", "unfollow") and ck:
            self._social_follow_cache[ck] = {"state": "checking" if action == "check" else "updating"}
            if self._sel_follow_target and self._sel_follow_target.get("cache_key") == ck:
                self._refresh_social_follow_ui()

        sess = phpsessid if phpsessid is not None else normalize_pixiv_phpsessid(self.pixiv_sess_edit.text())
        self._social_action_worker = SocialActionThread(
            action=action,
            target=target,
            pixiv_phpsessid=sess,
            proxy_url=self.proxy_edit.text().strip(),
            prefer_existing_cdp=self.chk_prefer_existing_cdp.isChecked(),
            cdp_endpoint_url=self.cdp_endpoint_edit.text().strip(),
            browser_executable=self.browser_exe_edit.text().strip(),
            profile_dir=self.config.resolved_chrome_profile_dir(),
        )
        self._social_action_worker.done_signal.connect(self._on_social_action_done)
        self._social_action_worker.start()

    def _on_social_action_done(self, cache_key: str, res: dict[str, Any]) -> None:
        if cache_key == "__verify_pixiv__":
            self.btn_pixiv_verify.setEnabled(True)
            if res.get("ok"):
                name = str(res.get("user_name") or res.get("user_id") or "已认证")
                self.config.pixiv_phpsessid = str(res.get("phpsessid") or "")
                self.config.pixiv_account_name = name
                self._social_follow_cache = {k: v for k, v in self._social_follow_cache.items() if not k.startswith("pixiv:")}
                self._persist_config()
                self._refresh_social_account_status_labels()
                self._refresh_social_follow_ui()
                QMessageBox.information(self, "Pixiv 验证成功", f"已连接 Pixiv 账号：{name}")
            else:
                self.pixiv_account_status_label.setText(f"❌ {res.get('detail') or '验证失败'}")
            return

        if cache_key:
            self._social_follow_cache[cache_key] = res
        resolved_uid_key = str(res.get("resolved_uid_key") or "").strip()
        if resolved_uid_key:
            self._social_follow_cache[resolved_uid_key] = res
        if res.get("state") == "not_linked":
            self.config.x_account_linked = False
            self._refresh_social_account_status_labels()
        self._refresh_social_follow_ui()

    def _on_social_follow_clicked(self) -> None:
        target = self._sel_follow_target
        if target is None:
            return
        plat = target.get("platform") or ""
        is_linked = (
            bool(normalize_pixiv_phpsessid(self.pixiv_sess_edit.text()))
            if plat == "pixiv"
            else (self.config.x_account_linked or has_saved_x_profile_session())
        )
        if not is_linked:
            self.tabs.setCurrentIndex(2)
            QMessageBox.information(
                self,
                "请先绑定账号",
                f"请先在「3. 引擎与代理设置」中完成 {'Pixiv' if plat == 'pixiv' else 'X'} 账号登录，然后返回即可直接关注。",
            )
            return

        entry = self._social_follow_cache.get(target.get("cache_key") or "")
        st = (entry or {}).get("state") or "idle"
        if st == "following":
            disp = target.get("display_name") or target.get("account_id") or ""
            ans = QMessageBox.question(
                self,
                "确认取消关注",
                f"确定要在 {'Pixiv' if plat == 'pixiv' else 'X'} 取消关注「{disp}」吗？",
            )
            if ans == QMessageBox.StandardButton.Yes:
                self._launch_social_action("unfollow", target)
        elif st == "not_following":
            self._launch_social_action("follow", target)
        else:
            self._launch_social_action("check", target)

    def _open_selected_in_ascii2d(self) -> None:
        it = self._selected_item()
        if it is None:
            QDesktopServices.openUrl(QUrl("https://ascii2d.net/"))
            self._show_notice("已打开 Ascii2d 网页（请先在左侧选中图片后再点「🌐 Ascii2d 搜此图」）", "info")
            return

        batch_busy = self._batch_worker is not None and self._batch_worker.isRunning()
        single_busy = self._single_ascii2d_worker is not None and self._single_ascii2d_worker.isRunning()
        if batch_busy or single_busy:
            cb = QApplication.clipboard()
            if cb is not None:
                cb.setText(str(Path(it.file_path)))
            QDesktopServices.openUrl(QUrl("https://ascii2d.net/"))
            self._show_notice(
                f"📋 已复制原图路径并打开 Ascii2d（点击网页「选择文件」后按 Ctrl+V 回车即可上传）：{it.file_name}",
                "info",
            )
            return

        self._sync_settings_to_config(include_orca=False)
        self.btn_open_ascii2d.setEnabled(False)
        self.btn_open_ascii2d.setText("⏳ Ascii2d 搜图中...")
        self._single_ascii2d_pending_path = it.file_path
        self._show_notice(
            f"🌐 正在打开 Ascii2d 自动上传「{it.file_name}」（如弹出人机验证勾选一次即可）...",
            "info",
        )
        try:
            worker = SingleAscii2dThread(
                file_path=it.file_path,
                dhash_hex=it.dhash_hex,
                proxy_url=self.proxy_edit.text().strip(),
                enrich_metadata=self.chk_fn_enrich.isChecked(),
                pixiv_phpsessid=normalize_pixiv_phpsessid(self.pixiv_sess_edit.text()),
                max_hamming=self.config.thumbnail_max_hamming,
                use_system_chrome=self.config.use_system_chrome,
                browser_executable=self.config.browser_executable,
                profile_dir=self.config.resolved_chrome_profile_dir(),
                prefer_existing_cdp=self.config.prefer_existing_cdp,
                cdp_endpoint_url=self.config.cdp_endpoint_url,
            )
            self._single_ascii2d_worker = worker
            self._active_ascii2d_threads.add(worker)
            worker.human_verify_signal.connect(self._on_human_verify_requested)
            worker.human_verify_resolved_signal.connect(self._on_human_verify_resolved)
            worker.done_signal.connect(self._on_single_ascii2d_done)
            worker.finished.connect(lambda w=worker: self._on_single_ascii2d_thread_finished(w))
            worker.start()
        except Exception as exc:
            self._restore_ascii2d_button()
            self._single_ascii2d_worker = None
            self._single_ascii2d_pending_path = ""
            self._show_notice(f"⚠️ 启动 Ascii2d 搜图失败：{exc}", "error")

    def _restore_ascii2d_button(self) -> None:
        self.btn_open_ascii2d.setEnabled(True)
        self.btn_open_ascii2d.setText("🌐 Ascii2d 搜此图")

    def _on_single_ascii2d_thread_finished(self, worker: SingleAscii2dThread) -> None:
        self._active_ascii2d_threads.discard(worker)
        if self._single_ascii2d_worker is worker:
            self._single_ascii2d_worker = None
            self._single_ascii2d_pending_path = ""
            self._restore_ascii2d_button()
            if self._batch_worker is None or not self._batch_worker.isRunning():
                self.human_verify_banner.hide()

    def _on_single_ascii2d_done(self, file_path: str, hits_dicts: list[dict[str, Any]], error_msg: str) -> None:
        self._single_ascii2d_pending_path = ""
        self._restore_ascii2d_button()
        if self._batch_worker is None or not self._batch_worker.isRunning():
            self.human_verify_banner.hide()

        prev_selected = self._selected_item()
        prev_selected_path = prev_selected.file_path if prev_selected is not None else None

        if error_msg:
            if "未能启动" in error_msg:
                cb = QApplication.clipboard()
                if cb is not None:
                    cb.setText(str(Path(file_path)))
                QDesktopServices.openUrl(QUrl("https://ascii2d.net/"))
                self._show_notice(
                    f"⚠️ 浏览器启动失败，已复制原图路径并打开 Ascii2d（点「选择文件」Ctrl+V 上传）：{error_msg}",
                    "warn",
                )
            else:
                self._show_notice(f"⚠️ {error_msg}", "warn")
            return

        if not hits_dicts:
            self._show_notice("Ascii2d 未返回有效候选来源", "warn")
            return

        it = self._items_by_path.get(file_path) or next(
            (x for x in self.current_items if x.file_path == file_path),
            None,
        )
        if it is None:
            self._show_notice(f"✅ Ascii2d 返回 {len(hits_dicts)} 条候选", "success")
            return

        from core.filename_parser import FilenameClue

        existing = list(it.engine_hits)
        seen = {(d.get("engine"), d.get("source_url"), d.get("title")) for d in existing}
        for hd in hits_dicts:
            k = (hd.get("engine"), hd.get("source_url"), hd.get("title"))
            if k not in seen:
                seen.add(k)
                existing.append(hd)

        hits_objs = [EngineHit.from_dict(d) for d in existing]
        clue = FilenameClue.from_dict(it.filename_clue)
        scored = score_image(hits_objs, it.ai_local_note, clue)
        scored_dict = scored.to_dict()
        it.engine_hits = existing
        it.scored = scored_dict
        self._items_by_path[it.file_path] = it
        self.current_items = list(self._items_by_path.values())

        store = PcTracerStore(self.config.db_path)
        try:
            if self.current_run_id:
                store.save_item_result(self.current_run_id, it.file_path, "done", existing, scored_dict)
            dhash_int = int(it.dhash_hex, 16) if it.dhash_hex else 0
            store.save_cache(it.sha256, dhash_int, existing, scored_dict)
        finally:
            store.close()

        if self.current_bundle is not None:
            self.current_bundle = generate_handoff_bundle(
                self.current_run_id,
                self.current_items,
                self.current_bundle.output_dir,
            )
        self._reload_table()
        # Preserve the user's current selection if they switched to another image mid-search.
        if prev_selected_path is None or prev_selected_path == file_path:
            self._on_table_selection_changed()
        self._show_notice(
            f"✅ 「{it.file_name}」Ascii2d 搜图完成：{len(hits_dicts)} 条候选，当前判定：{scored.tier}",
            "success",
        )

    def _reveal_selected_file(self) -> None:
        it = self._selected_item()
        if it is None:
            return
        p = Path(it.file_path)
        if p.exists():
            subprocess.Popen(["explorer", "/select,", str(p)])

    def _organize_now(self) -> None:
        if not self.current_items:
            QMessageBox.information(self, "暂无结果", "请先运行批量溯源。")
            return
        self._sync_settings_to_config(include_orca=False)
        mode = str(self.mode_combo.currentData() or "copy")
        out_dir = self._resolved_output_dir()
        if self.current_bundle is None:
            self.current_bundle = generate_handoff_bundle(self.current_run_id or "manual", self.current_items, out_dir)
        manifest = json.loads(self.current_bundle.manifest_path.read_text(encoding="utf-8"))
        res = apply_organize_plan(
            manifest.get("items") or [],
            out_dir,
            mode=mode,
            write_metadata=self.config.write_metadata_on_organize,
        )
        meta_line = f"\n已无损写入 XMP/EXIF 元数据：{res.metadata_written_count} 张" if res.metadata_written_count else ""
        QMessageBox.information(
            self,
            "归档完成",
            f"模式：{res.mode}\n已处理 {res.processed_count} 张图片{meta_line}\n报告：{res.report_path}\n"
            + (f"一键撤销脚本：{res.undo_script_path}" if res.undo_script_path else ""),
        )

    def _open_gallery_html(self) -> None:
        if self.current_bundle and self.current_bundle.gallery_html_path.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.current_bundle.gallery_html_path)))
        else:
            QMessageBox.information(self, "尚无画廊", "请先运行一次批量溯源。")

    # Orca Tab Handlers
    def _refresh_orca_environment(self) -> None:
        self.orca_status_label.setText("Orca 状态：正在检测本地 Orca CLI...")
        self._orca_refresh_worker = OrcaRefreshThread(self.bridge)
        self._orca_refresh_worker.loaded_signal.connect(self._on_orca_loaded)
        self._orca_refresh_worker.start()

    def _on_orca_loaded(
        self,
        running: bool,
        msg: str,
        agents: list[OrcaInstalledAgent],
        worktrees: list[OrcaWorktreeInfo],
        sessions: list[OrcaSessionInfo],
    ) -> None:
        self.orca_status_label.setText(f"Orca 状态：{'🟢 ' if running else '🔴 '}{msg}")
        self.orca_agent_combo.clear()
        default_idx = 0
        for idx, ag in enumerate(agents):
            tag = " (Orca默认)" if ag.is_default else ""
            self.orca_agent_combo.addItem(f"{ag.name} [{ag.id}]{tag}", ag.id)
            if self.config.orca_default_agent and ag.id == self.config.orca_default_agent:
                default_idx = idx
            elif not self.config.orca_default_agent and ag.is_default:
                default_idx = idx
        if agents:
            self.orca_agent_combo.setCurrentIndex(default_idx)

        self.orca_worktree_combo.clear()
        self.orca_worktree_combo.addItem("当前目录所在工作区 (自动)", "")
        for wt in worktrees:
            self.orca_worktree_combo.addItem(f"{wt.display_name} — {wt.path}", wt.id)

        self.orca_session_combo.clear()
        for sess in sessions:
            title_short = sess.title[:40] if sess.title else sess.orca_session_id[:12]
            self.orca_session_combo.addItem(
                f"[{sess.agent}/{sess.state}] {sess.workspace} - {title_short}",
                sess.orca_session_id,
            )

    def _on_orca_mode_tab_changed(self, index: int) -> None:
        if index == 1:
            self.btn_dispatch_orca.setText("📤 投递给已有 Orca 会话")
        else:
            self.btn_dispatch_orca.setText("🚀 启动新 Orca 会话")

    def _refresh_preset_combo(self) -> None:
        self.preset_combo.blockSignals(True)
        self.preset_combo.clear()
        for p in list_all_presets(self.config.custom_presets):
            self.preset_combo.addItem(p.title, p.template)
        self.preset_combo.blockSignals(False)
        self._on_preset_changed()

    def _on_preset_changed(self) -> None:
        tmpl = str(self.preset_combo.currentData() or "")
        if not tmpl:
            return
        out_dir = self._resolved_output_dir()
        manifest_path = str(self.current_bundle.manifest_path) if self.current_bundle else str(out_dir / "batch_manifest.json")
        unmatched_path = str(self.current_bundle.unmatched_path) if self.current_bundle else str(out_dir / "unmatched_queue.json")
        mode = str(self.mode_combo.currentData() or "copy")
        rendered = render_prompt_template(
            tmpl,
            manifest_path=manifest_path,
            unmatched_path=unmatched_path,
            output_dir=str(out_dir),
            pc_cli_path=PC_CLI_PATH,
            server_cli_path=SERVER_CLI_PATH,
            organize_mode=mode,
        )
        self.prompt_edit.setPlainText(rendered)

    def _save_custom_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "保存自定义预设", "输入预设名称:")
        if ok and name.strip():
            self.config.custom_presets[name.strip()] = self.prompt_edit.toPlainText()
            self._persist_config()
            self._refresh_preset_combo()

    @staticmethod
    def _editable_combo_value(combo: QComboBox) -> str:
        """Return bound item data when unchanged, or custom text typed by the user."""
        idx = combo.currentIndex()
        if idx >= 0 and combo.currentText() == combo.itemText(idx):
            data = combo.itemData(idx)
            if data is not None:
                return str(data).strip()
        return combo.currentText().strip()

    def _dispatch_to_orca(self) -> None:
        prompt = self.prompt_edit.toPlainText().strip()
        if not prompt:
            QMessageBox.warning(self, "指令为空", "请先填写要发送给 Orca Agent 的任务指令。")
            return
        out_dir = self._resolved_output_dir()
        prompt_file = out_dir / "agent_prompt.md"

        self.btn_dispatch_orca.setEnabled(False)
        self.orca_log_edit.appendPlainText("正在向 Orca 派发任务...")

        if self.orca_mode_tabs.currentIndex() == 1:
            sess_id = self._editable_combo_value(self.orca_session_combo)
            if not sess_id:
                self.btn_dispatch_orca.setEnabled(True)
                QMessageBox.warning(self, "未选择会话", "请先刷新并选择一个运行中的 Orca 会话。")
                return
            subject = self.orca_subject_edit.text().strip() or "二次元批量图片溯源与整理任务"
            fn = lambda: self.bridge.handoff_to_session(
                session_id=sess_id,
                subject=subject,
                prompt=prompt,
                body_file=prompt_file,
            )
        else:
            agent_id = str(self.orca_agent_combo.currentData() or "dsh")
            wt_sel = self._editable_combo_value(self.orca_worktree_combo)
            if wt_sel == "当前目录所在工作区 (自动)":
                wt_sel = ""
            model = self.orca_model_edit.text().strip()
            effort = str(self.orca_effort_combo.currentData() or "")
            surface = str(self.orca_surface_combo.currentData() or "auto")
            focus = self.chk_orca_focus.isChecked()
            fn = lambda: self.bridge.launch_agent(
                agent_id=agent_id,
                prompt=prompt,
                worktree_selector=wt_sel,
                model=model,
                effort=effort,
                surface=surface,
                focus=focus,
                prompt_file=prompt_file,
            )

        self._orca_dispatch_worker = OrcaDispatchThread(fn)
        self._orca_dispatch_worker.done_signal.connect(self._on_orca_dispatch_done)
        self._orca_dispatch_worker.start()

    def _on_orca_dispatch_done(self, res: OrcaDispatchResult) -> None:
        self.btn_dispatch_orca.setEnabled(True)
        if res.session_handle:
            self.last_session_handle = res.session_handle
        status_txt = "✅ 成功" if res.ok else "❌ 失败"
        self.orca_log_edit.appendPlainText(
            f"{status_txt} [{res.mode}] handle={res.session_handle or '-'} | {res.detail}"
        )

    def _read_orca_reply(self) -> None:
        target = self.last_session_handle or str(self.orca_session_combo.currentData() or "")
        if not target:
            QMessageBox.information(self, "暂无目标会话", "请先派发一次任务或在列表中选择一个会话。")
            return
        if self._orca_read_worker is not None and self._orca_read_worker.isRunning():
            return
        self.btn_read_orca.setEnabled(False)
        self.orca_log_edit.appendPlainText(f"正在读取会话进展: {target} ...")
        self._orca_read_worker = OrcaReadThread(self.bridge, target)
        self._orca_read_worker.done_signal.connect(self._on_orca_read_done)
        self._orca_read_worker.start()

    def _on_orca_read_done(self, ok: bool, data: dict[str, Any], err: str) -> None:
        self.btn_read_orca.setEnabled(True)
        self._orca_read_worker = None
        if not ok:
            self.orca_log_edit.appendPlainText(f"读取失败: {err}")
            return
        result = data.get("result") or {}
        state = result.get("state") or "unknown"
        reply = result.get("lastAssistantMessage") or result.get("reply") or json.dumps(result, ensure_ascii=False)[:1000]
        self.orca_log_edit.appendPlainText(f"--- 会话状态 [{state}] ---\n{reply}\n")
