"""SHA256 and 64-bit difference perceptual hash (dHash) utilities."""

from __future__ import annotations

import hashlib
import io
from PIL import Image, ImageOps


def compute_dhash(image_bytes: bytes) -> int:
    """Compute a 64-bit horizontal difference hash (dHash) from image bytes."""
    with Image.open(io.BytesIO(image_bytes)) as img:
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
            left = pixels[offset + col]
            right = pixels[offset + col + 1]
            value = (value << 1) | (1 if left > right else 0)
    return value


def compute_hashes(image_bytes: bytes) -> tuple[str, int]:
    """Return (sha256_hex, dhash_int) for an uploaded image."""
    sha256_hex = hashlib.sha256(image_bytes).hexdigest()
    try:
        dhash = compute_dhash(image_bytes)
    except Exception:
        dhash = 0
    return sha256_hex, dhash


def hamming_distance(h1: int, h2: int) -> int:
    """Return Hamming distance between two 64-bit integer hashes."""
    return ((h1 ^ h2) & 0xFFFFFFFFFFFFFFFF).bit_count()


def normalize_for_model(image_bytes: bytes, max_side: int = 1024, quality: int = 84) -> tuple[bytes, str]:
    """Resize/compress image on server side if oversized before forwarding to AI model."""
    try:
        with Image.open(io.BytesIO(image_bytes)) as img:
            normalized = ImageOps.exif_transpose(img)
            if normalized.mode not in ("RGB", "RGBA"):
                normalized = normalized.convert("RGB")
            if normalized.mode == "RGBA":
                bg = Image.new("RGB", normalized.size, (255, 255, 255))
                bg.paste(normalized, mask=normalized.split()[3])
                normalized = bg

            w, h = normalized.size
            if max(w, h) > max_side:
                scale = max_side / float(max(w, h))
                normalized = normalized.resize(
                    (max(1, int(w * scale)), max(1, int(h * scale))),
                    Image.Resampling.LANCZOS,
                )

            buf = io.BytesIO()
            normalized.save(buf, format="JPEG", quality=quality, optimize=True)
            return buf.getvalue(), "image/jpeg"
    except Exception:
        return image_bytes, "image/jpeg"
