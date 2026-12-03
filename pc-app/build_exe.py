"""Build script to package ACG Image Tracer PC into a windowed Windows executable."""

from __future__ import annotations

import argparse
import importlib.util
import subprocess
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
ICON_PATH = ROOT / "assets" / "app_icon.ico"

EXCLUDED_MODULES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtSql",
    "PySide6.QtPdf",
    "PySide6.QtCharts",
    "PySide6.QtDesigner",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtSensors",
    "PySide6.QtWebSockets",
    "tkinter",
    "matplotlib",
    "numpy",
    "scipy",
    "pytest",
]


def ensure_app_icon(target: Path = ICON_PATH, force: bool = False) -> Path:
    """Generate a crisp multi-resolution .ico file using Pillow."""
    if target.is_file() and not force:
        return target

    target.parent.mkdir(parents=True, exist_ok=True)
    size = 512
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Dark-indigo rounded square background
    draw.rounded_rectangle([24, 24, 488, 488], radius=112, fill=(24, 28, 44, 255), outline=(91, 110, 225, 255), width=14)
    # Soft inner accent glow ring
    draw.rounded_rectangle([46, 46, 466, 466], radius=94, fill=(32, 39, 64, 255))

    # Magnifying glass lens ring
    cx, cy, r = 222, 222, 108
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(48, 60, 108, 255), outline=(159, 176, 255, 255), width=26)

    # Inner cyan-indigo highlight crescent
    draw.ellipse([cx - 64, cy - 64, cx + 64, cy + 64], fill=(91, 110, 225, 190))

    # Handle
    draw.line([(304, 304), (402, 402)], fill=(159, 176, 255, 255), width=40)
    draw.ellipse([382, 382, 422, 422], fill=(159, 176, 255, 255))

    # Four-point sparkle accent (top-right inside badge)
    sx, sy = 368, 138
    spark = [
        (sx, sy - 42),
        (sx + 13, sy - 13),
        (sx + 42, sy),
        (sx + 13, sy + 13),
        (sx, sy + 42),
        (sx - 13, sy + 13),
        (sx - 42, sy),
        (sx - 13, sy - 13),
    ]
    draw.polygon(spark, fill=(255, 214, 120, 255))

    ico_sizes = [(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)]
    img.save(target, format="ICO", sizes=ico_sizes)
    return target


def build_executable(regen_icon: bool = False, distpath: Path | None = None) -> int:
    if importlib.util.find_spec("PyInstaller") is None:
        print(
            "PyInstaller is not installed in the active Python environment.\n"
            "Install it first via:\n"
            f"    {sys.executable} -m pip install pyinstaller",
            file=sys.stderr,
        )
        return 1

    icon_file = ensure_app_icon(force=regen_icon)

    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--windowed",
        "--noconfirm",
        "--clean",
        "--name",
        "AcgImageTracerPC",
    ]
    if distpath is not None:
        resolved_dist = Path(distpath).resolve()
        resolved_dist.mkdir(parents=True, exist_ok=True)
        cmd.extend(["--distpath", str(resolved_dist)])
    else:
        resolved_dist = ROOT / "dist"
    cmd.extend([
        "--icon",
        str(icon_file),
        "--add-data",
        f"{icon_file};assets",
        "--collect-data",
        "certifi",
        "--collect-data",
        "PicImageSearch",
        "--collect-data",
        "playwright",
        "--collect-binaries",
        "playwright",
        "--hidden-import",
        "playwright.async_api",
        "--hidden-import",
        "PicImageSearch",
        "--hidden-import",
        "piexif",
        "--hidden-import",
        "bs4",
        "--hidden-import",
        "PIL.PngImagePlugin",
    ])
    for mod in EXCLUDED_MODULES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "main.py"))

    print("Running PyInstaller:", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=str(ROOT))
    if proc.returncode != 0:
        return proc.returncode

    exe_path = resolved_dist / "AcgImageTracerPC" / "AcgImageTracerPC.exe"
    print(f"Built executable: {exe_path}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Package ACG Image Tracer PC into a standalone Windows .exe")
    parser.add_argument("--regen-icon", action="store_true", help="Regenerate assets/app_icon.ico before building")
    parser.add_argument("--distpath", type=Path, default=None, help="Custom PyInstaller output dist directory")
    args = parser.parse_args()
    return build_executable(regen_icon=args.regen_icon, distpath=args.distpath)


if __name__ == "__main__":
    raise SystemExit(main())
