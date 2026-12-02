"""Folder image discovery, AI generation metadata inspection, and perceptual dHash dedupe."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path

from PIL import ExifTags, Image, ImageOps

from .filename_parser import FilenameClue, parse_filename_clue

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"}

AI_METADATA_KEYS = ("parameters", "prompt", "workflow", "Comment", "Description")
AI_SIGNATURE_TOKENS = (
    "negative prompt:",
    "steps:",
    "sampler:",
    "cfg scale:",
    "novelai",
    "comfyui",
    "stable diffusion",
    "nai diffusion",
    "controlnet",
)


@dataclass(slots=True)
class ScannedImage:
    """Metadata and perceptual fingerprints for a single local image."""

    file_path: str
    file_name: str
    file_size: int
    width: int
    height: int
    sha256: str
    dhash: int
    dhash_hex: str
    ai_local_note: str = ""
    filename_clue: FilenameClue = field(default_factory=FilenameClue)
    duplicate_of: str | None = None

    @property
    def pixel_area(self) -> int:
        return self.width * self.height


@dataclass(slots=True)
class ScanSummary:
    """Result of scanning one or more folders/files with duplicate grouping."""

    items: list[ScannedImage] = field(default_factory=list)
    duplicate_groups: dict[str, list[str]] = field(default_factory=dict)

    @property
    def unique_count(self) -> int:
        return sum(1 for it in self.items if it.duplicate_of is None)

    @property
    def duplicate_count(self) -> int:
        return sum(1 for it in self.items if it.duplicate_of is not None)

    @property
    def ai_local_count(self) -> int:
        return sum(1 for it in self.items if bool(it.ai_local_note))


def compute_dhash_from_image(img: Image.Image) -> int:
    """Compute a 64-bit horizontal difference hash (compatible with server/tracer_core)."""
    normalized = ImageOps.exif_transpose(img).convert("L")
    resized = normalized.resize((9, 8), Image.Resampling.LANCZOS)
    if hasattr(resized, "get_flattened_data"):
        pixels = list(resized.get_flattened_data())
    else:
        pixels = list(resized.getdata())

    value = 0
    for row in range(8):
        offset = row * 9
        for col in range(8):
            value = (value << 1) | (1 if pixels[offset + col] > pixels[offset + col + 1] else 0)
    return value


def hamming_distance(h1: int, h2: int) -> int:
    return ((h1 ^ h2) & 0xFFFFFFFFFFFFFFFF).bit_count()


def inspect_ai_metadata_from_image(img: Image.Image) -> str:
    """Inspect PNG text chunks or EXIF UserComment for Stable Diffusion / NovelAI / ComfyUI tags."""
    candidates: list[str] = []
    info = getattr(img, "info", {}) or {}
    for key in AI_METADATA_KEYS:
        val = info.get(key)
        if val:
            candidates.append(f"{key}:{str(val)[:500]}")
    software = str(info.get("Software") or "")
    if software:
        candidates.append(f"Software:{software}")

    try:
        exif = img.getexif()
        if exif:
            for tag_id, val in exif.items():
                tag_name = ExifTags.TAGS.get(tag_id, "")
                if tag_name in ("UserComment", "ImageDescription", "Software") and val:
                    if isinstance(val, bytes):
                        txt = val.decode("utf-8", errors="ignore")
                    else:
                        txt = str(val)
                    candidates.append(f"{tag_name}:{txt[:500]}")
    except Exception:
        pass

    combined = "\n".join(candidates)
    lowered = combined.lower()
    for token in AI_SIGNATURE_TOKENS:
        if token in lowered:
            if "comfyui" in lowered or ("prompt:" in lowered and "workflow:" in lowered):
                return "ComfyUI 本地生成图 (含工作流元数据)"
            if "novelai" in lowered or "nai diffusion" in lowered:
                return "NovelAI 生成图 (含隐含参数)"
            return "Stable Diffusion 本地生成图 (含生成参数)"
    if "parameters:" in lowered and ("steps" in lowered or "model" in lowered):
        return "AI 绘图生成图 (含 PNG parameters)"
    return ""


def inspect_single_image(path: Path) -> ScannedImage | None:
    """Read image bytes, compute SHA256/dHash/dimensions, and detect local AI generation metadata."""
    try:
        raw = path.read_bytes()
    except OSError:
        return None
    if not raw:
        return None
    sha256_hex = hashlib.sha256(raw).hexdigest()

    try:
        with Image.open(path) as img:
            transposed = ImageOps.exif_transpose(img)
            w, h = transposed.size
            dhash = compute_dhash_from_image(img)
            ai_note = inspect_ai_metadata_from_image(img)
    except Exception:
        return None

    clue = parse_filename_clue(path.name)
    return ScannedImage(
        file_path=str(path.resolve()),
        file_name=path.name,
        file_size=len(raw),
        width=w,
        height=h,
        sha256=sha256_hex,
        dhash=dhash,
        dhash_hex=f"{dhash & 0xFFFFFFFFFFFFFFFF:016x}",
        ai_local_note=ai_note,
        filename_clue=clue,
    )


def discover_image_paths(inputs: list[Path]) -> list[Path]:
    """Recursively collect image files while skipping our own output/thumbnail folders."""
    discovered: list[Path] = []
    seen: set[str] = set()
    for entry in inputs:
        if not entry.exists():
            continue
        if entry.is_file():
            if entry.suffix.lower() in IMAGE_EXTENSIONS:
                key = str(entry.resolve()).lower()
                if key not in seen:
                    seen.add(key)
                    discovered.append(entry.resolve())
        elif entry.is_dir():
            for child in sorted(entry.rglob("*")):
                if not child.is_file():
                    continue
                if "_acg_tracer_output" in child.parts or "_thumbnails" in child.parts:
                    continue
                if child.suffix.lower() in IMAGE_EXTENSIONS:
                    key = str(child.resolve()).lower()
                    if key not in seen:
                        seen.add(key)
                        discovered.append(child.resolve())
    return discovered


def scan_folders(inputs: list[Path], max_hamming: int = 4) -> ScanSummary:
    """
    Scan inputs and group visually duplicate images (hamming <= max_hamming).
    The highest-resolution image in each group is elected as the representative
    (`duplicate_of = None`) so lower-res copies inherit results without redundant searches.
    """
    paths = discover_image_paths(inputs)
    scanned: list[ScannedImage] = []
    for p in paths:
        item = inspect_single_image(p)
        if item is not None:
            scanned.append(item)

    # Sort descending by resolution so the sharpest version becomes group representative first
    ordered = sorted(scanned, key=lambda x: (x.pixel_area, x.file_size), reverse=True)
    representatives: list[ScannedImage] = []
    groups: dict[str, list[str]] = {}

    for item in ordered:
        matched_rep: ScannedImage | None = None
        for rep in representatives:
            if item.sha256 == rep.sha256 or (
                item.dhash != 0 and rep.dhash != 0 and hamming_distance(item.dhash, rep.dhash) <= max_hamming
            ):
                matched_rep = rep
                break
        if matched_rep is None:
            item.duplicate_of = None
            representatives.append(item)
            groups[item.sha256] = [item.file_path]
        else:
            item.duplicate_of = matched_rep.sha256
            groups[matched_rep.sha256].append(item.file_path)

    # Restore original path order for predictable UI presentation
    path_rank = {str(p.resolve()): idx for idx, p in enumerate(paths)}
    scanned.sort(key=lambda x: path_rank.get(x.file_path, 0))
    return ScanSummary(items=scanned, duplicate_groups=groups)
