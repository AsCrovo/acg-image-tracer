"""Windows Explorer per-user context menu integration (HKCU, zero UAC required)."""

from __future__ import annotations

import sys
from pathlib import Path

from .config import APP_DIR, RESOURCE_DIR

MENU_KEY_NAME = "AcgImageTracerPC"
MENU_LABEL = "使用 ACG Image Tracer 溯源"
SUBKEY_TARGETS = (
    rf"Software\Classes\SystemFileAssociations\image\shell\{MENU_KEY_NAME}",
    rf"Software\Classes\Directory\shell\{MENU_KEY_NAME}",
    rf"Software\Classes\Directory\Background\shell\{MENU_KEY_NAME}",
)


def resolve_launch_command() -> tuple[str, str]:
    """Return (command_prefix, icon_path) for Explorer shell verbs."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).resolve()
        icon = RESOURCE_DIR / "assets" / "app_icon.ico"
        return f'"{exe}"', str(icon if icon.is_file() else exe)

    packaged_exe = APP_DIR / "dist" / "AcgImageTracerPC" / "AcgImageTracerPC.exe"
    icon = APP_DIR / "assets" / "app_icon.ico"
    if packaged_exe.is_file():
        return f'"{packaged_exe.resolve()}"', str(icon if icon.is_file() else packaged_exe.resolve())

    py_exe = Path(sys.executable).resolve()
    pyw_exe = py_exe.with_name("pythonw.exe")
    runner = pyw_exe if pyw_exe.is_file() else py_exe
    main_py = (APP_DIR / "main.py").resolve()
    return f'"{runner}" "{main_py}"', str(icon if icon.is_file() else "")


def is_context_menu_installed() -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, SUBKEY_TARGETS[0]):
            return True
    except OSError:
        return False


def install_context_menu() -> tuple[bool, str]:
    """Register per-user Explorer right-click menu items under HKCU\\Software\\Classes."""
    if sys.platform != "win32":
        return False, "仅 Windows 系统支持资源管理器右键菜单集成。"
    import winreg

    cmd_prefix, icon_path = resolve_launch_command()
    entries = [
        (SUBKEY_TARGETS[0], f'{cmd_prefix} "%1" --auto-start'),
        (SUBKEY_TARGETS[1], f'{cmd_prefix} "%1"'),
        (SUBKEY_TARGETS[2], f'{cmd_prefix} "%V"'),
    ]
    try:
        for base_subkey, cmd_value in entries:
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, base_subkey) as key:
                winreg.SetValueEx(key, "", 0, winreg.REG_SZ, MENU_LABEL)
                if icon_path:
                    winreg.SetValueEx(key, "Icon", 0, winreg.REG_SZ, icon_path)
            with winreg.CreateKey(winreg.HKEY_CURRENT_USER, rf"{base_subkey}\command") as cmd_key:
                winreg.SetValueEx(cmd_key, "", 0, winreg.REG_SZ, cmd_value)
        return True, "已添加到 Windows 右键菜单（图片 / 文件夹均可直接右键启动）。"
    except OSError as exc:
        return False, f"写入右键菜单失败: {exc}"


def _delete_tree(winreg_mod, root_key, subkey: str) -> None:
    try:
        with winreg_mod.OpenKey(root_key, subkey, 0, winreg_mod.KEY_ALL_ACCESS) as key:
            while True:
                try:
                    child = winreg_mod.EnumKey(key, 0)
                    _delete_tree(winreg_mod, root_key, rf"{subkey}\{child}")
                except OSError:
                    break
        winreg_mod.DeleteKey(root_key, subkey)
    except FileNotFoundError:
        pass


def uninstall_context_menu() -> tuple[bool, str]:
    """Remove per-user Explorer right-click menu entries."""
    if sys.platform != "win32":
        return False, "仅 Windows 系统支持此操作。"
    import winreg

    try:
        for base_subkey in SUBKEY_TARGETS:
            _delete_tree(winreg, winreg.HKEY_CURRENT_USER, base_subkey)
        return True, "已从 Windows 右键菜单移除。"
    except OSError as exc:
        return False, f"移除右键菜单失败: {exc}"
