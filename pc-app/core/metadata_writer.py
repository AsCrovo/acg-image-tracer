"""Lossless provenance metadata writer (PNG iTXt/tEXt, JPEG EXIF+XMP APP1, WebP RIFF)."""

from __future__ import annotations

import io
import logging
import os
import struct
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import piexif
from PIL import Image
from PIL.PngImagePlugin import PngInfo

logger = logging.getLogger(__name__)

_JPEG_XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"


@dataclass(slots=True)
class ImageProvenanceMetadata:
    """Structured provenance fields written losslessly into archived image files."""

    title: str = ""
    artist: str = ""
    work: str = ""
    character: str = ""
    source_url: str = ""
    tags: list[str] = field(default_factory=list)
    note: str = ""

    @property
    def has_content(self) -> bool:
        return any(
            (
                self.title.strip(),
                self.artist.strip(),
                self.work.strip(),
                self.character.strip(),
                self.source_url.strip(),
                self.tags,
            )
        )


def metadata_from_item(item: dict[str, Any]) -> ImageProvenanceMetadata:
    """Build ImageProvenanceMetadata from a batch manifest or plan item dict."""
    scored = item.get("scored") if isinstance(item.get("scored"), dict) else {}
    tags_raw = item.get("tags") or scored.get("tags") or []
    tags = [str(t).strip() for t in tags_raw if str(t).strip()]
    return ImageProvenanceMetadata(
        title=str(item.get("best_title") or item.get("title") or scored.get("best_title") or "").strip(),
        artist=str(item.get("best_artist") or item.get("artist") or scored.get("best_artist") or "").strip(),
        work=str(item.get("best_work") or item.get("work") or scored.get("best_work") or "").strip(),
        character=str(
            item.get("best_character") or item.get("character") or scored.get("best_character") or ""
        ).strip(),
        source_url=str(
            item.get("best_source_url") or item.get("source_url") or scored.get("best_source_url") or ""
        ).strip(),
        tags=tags,
        note=str(item.get("reason") or scored.get("reason") or "").strip(),
    )


def _combined_keywords(meta: ImageProvenanceMetadata) -> list[str]:
    ordered: list[str] = []
    for cand in [meta.work, meta.character, *meta.tags]:
        clean = cand.strip()
        if clean:
            ordered.append(clean)
    return list(dict.fromkeys(ordered))


def build_xmp_packet(meta: ImageProvenanceMetadata) -> bytes:
    """Build a standard UTF-8 XMP RDF packet embedding creator, subjects, and source URL."""
    title_text = escape(meta.title or meta.work or meta.artist or "ACG Artwork")
    desc_parts = [p for p in (meta.note, f"Source: {meta.source_url}" if meta.source_url else "") if p]
    desc_text = escape(" | ".join(desc_parts))
    keywords = _combined_keywords(meta)

    creator_block = ""
    if meta.artist.strip():
        creator_block = (
            "<dc:creator><rdf:Seq>"
            f"<rdf:li>{escape(meta.artist.strip())}</rdf:li>"
            "</rdf:Seq></dc:creator>"
        )

    subject_block = ""
    if keywords:
        items_xml = "".join(f"<rdf:li>{escape(k)}</rdf:li>" for k in keywords)
        subject_block = f"<dc:subject><rdf:Bag>{items_xml}</rdf:Bag></dc:subject>"

    source_block = ""
    if meta.source_url.strip():
        esc_url = escape(meta.source_url.strip())
        source_block = (
            f"<xmp:Identifier><rdf:Bag><rdf:li>{esc_url}</rdf:li></rdf:Bag></xmp:Identifier>"
            f"<photoshop:Source>{esc_url}</photoshop:Source>"
        )

    packet = (
        '<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>'
        '<x:xmpmeta xmlns:x="adobe:ns:meta/">'
        '<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
        '<rdf:Description rdf:about="" '
        'xmlns:dc="http://purl.org/dc/elements/1.1/" '
        'xmlns:xmp="http://ns.adobe.com/xap/1.0/" '
        'xmlns:photoshop="http://ns.adobe.com/photoshop/1.0/">'
        f"<dc:title><rdf:Alt><rdf:li xml:lang=\"x-default\">{title_text}</rdf:li></rdf:Alt></dc:title>"
        f"<dc:description><rdf:Alt><rdf:li xml:lang=\"x-default\">{desc_text}</rdf:li></rdf:Alt></dc:description>"
        f"{creator_block}"
        f"{subject_block}"
        f"{source_block}"
        "</rdf:Description>"
        "</rdf:RDF>"
        "</x:xmpmeta>"
        '<?xpacket end="w"?>'
    )
    return packet.encode("utf-8")


def _build_exif_bytes(meta: ImageProvenanceMetadata, raw_tiff_only: bool = False) -> bytes:
    """Build EXIF binary block including Windows Explorer searchable XP* UTF-16LE tags."""
    zeroth: dict[int, Any] = {}
    if meta.artist.strip():
        zeroth[piexif.ImageIFD.Artist] = meta.artist.strip().encode("utf-8")
    desc_parts = [p for p in (meta.work, meta.character, meta.source_url) if p]
    if desc_parts:
        zeroth[piexif.ImageIFD.ImageDescription] = " | ".join(desc_parts).encode("utf-8")
    if meta.title.strip():
        zeroth[piexif.ImageIFD.XPTitle] = meta.title.strip().encode("utf-16le") + b"\x00\x00"
    kw = _combined_keywords(meta)
    if kw:
        zeroth[piexif.ImageIFD.XPKeywords] = ";".join(kw).encode("utf-16le") + b"\x00\x00"
    if meta.source_url.strip():
        zeroth[piexif.ImageIFD.XPComment] = meta.source_url.strip().encode("utf-16le") + b"\x00\x00"

    dumped = piexif.dump({"0th": zeroth, "Exif": {}, "GPS": {}, "1st": {}})
    if raw_tiff_only and dumped.startswith(b"Exif\x00\x00"):
        return dumped[6:]
    return dumped


def _write_png_metadata(file_path: Path, meta: ImageProvenanceMetadata, xmp_bytes: bytes) -> bool:
    tmp_path: Path | None = None
    try:
        with Image.open(file_path) as img:
            pnginfo = PngInfo()
            for key, val in (getattr(img, "info", {}) or {}).items():
                if not isinstance(key, str) or key == "XML:com.adobe.xmp":
                    continue
                if isinstance(val, str):
                    pnginfo.add_text(key, val)
            if meta.artist.strip():
                pnginfo.add_itxt("Author", meta.artist.strip())
            if meta.title.strip():
                pnginfo.add_itxt("Title", meta.title.strip())
            if meta.source_url.strip():
                pnginfo.add_itxt("Source", meta.source_url.strip())
            desc = " | ".join(p for p in (meta.work, meta.character, meta.note) if p)
            if desc:
                pnginfo.add_itxt("Description", desc)
            pnginfo.add_itxt("XML:com.adobe.xmp", xmp_bytes.decode("utf-8"), zip=False)

            fd, tmp_name = tempfile.mkstemp(prefix=".meta_", suffix=".png", dir=str(file_path.parent))
            os.close(fd)
            tmp_path = Path(tmp_name)
            save_kwargs: dict[str, Any] = {"format": "PNG", "pnginfo": pnginfo}
            icc = (getattr(img, "info", {}) or {}).get("icc_profile")
            if isinstance(icc, (bytes, bytearray)) and icc:
                save_kwargs["icc_profile"] = bytes(icc)
            dpi = (getattr(img, "info", {}) or {}).get("dpi")
            if dpi is not None:
                save_kwargs["dpi"] = dpi
            img.save(tmp_path, **save_kwargs)
        os.replace(tmp_path, file_path)
        return True
    except Exception as exc:
        logger.debug("PNG metadata write failed for %s: %s", file_path, exc)
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        return False


def _inject_jpeg_xmp(jpeg_bytes: bytes, xmp_bytes: bytes) -> bytes:
    """Replace or insert an APP1 XMP segment directly into a JPEG byte stream without re-encoding."""
    if not jpeg_bytes.startswith(b"\xff\xd8"):
        return jpeg_bytes

    payload = _JPEG_XMP_HEADER + xmp_bytes
    if len(payload) + 2 > 65535:
        return jpeg_bytes

    app1_segment = b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload
    out = bytearray(b"\xff\xd8")
    pos = 2
    n = len(jpeg_bytes)
    inserted = False

    while pos + 1 < n:
        if jpeg_bytes[pos] != 0xFF:
            out.extend(jpeg_bytes[pos:])
            break
        marker = jpeg_bytes[pos + 1]
        if marker in (0xDA, 0xD9):  # SOS or EOI
            if not inserted:
                out.extend(app1_segment)
                inserted = True
            out.extend(jpeg_bytes[pos:])
            break
        if pos + 4 > n:
            out.extend(jpeg_bytes[pos:])
            break
        seg_len = struct.unpack(">H", jpeg_bytes[pos + 2 : pos + 4])[0]
        seg_end = pos + 2 + seg_len
        if seg_len < 2 or seg_end > n:
            out.extend(jpeg_bytes[pos:])
            break
        seg_payload = jpeg_bytes[pos + 4 : seg_end]
        if marker == 0xE1 and seg_payload.startswith(_JPEG_XMP_HEADER):
            pos = seg_end
            continue
        out.extend(jpeg_bytes[pos:seg_end])
        if marker == 0xE0 and not inserted:
            out.extend(app1_segment)
            inserted = True
        pos = seg_end

    if not inserted:
        return jpeg_bytes[:2] + app1_segment + jpeg_bytes[2:]
    return bytes(out)


def _atomic_write_bytes(file_path: Path, data: bytes, suffix: str) -> None:
    fd, tmp_name = tempfile.mkstemp(prefix=".meta_", suffix=suffix, dir=str(file_path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, file_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _write_jpeg_metadata(file_path: Path, meta: ImageProvenanceMetadata, xmp_bytes: bytes) -> bool:
    try:
        raw = file_path.read_bytes()
        exif_bytes = _build_exif_bytes(meta, raw_tiff_only=False)
        buf = io.BytesIO()
        piexif.insert(exif_bytes, raw, buf)
        with_exif = buf.getvalue()
        with_xmp = _inject_jpeg_xmp(with_exif, xmp_bytes)
        _atomic_write_bytes(file_path, with_xmp, file_path.suffix or ".jpg")
        return True
    except Exception as exc:
        logger.debug("JPEG metadata write failed for %s: %s", file_path, exc)
        return False


def _riff_chunk(fourcc: bytes, payload: bytes) -> bytes:
    pad = b"\x00" if (len(payload) % 2 == 1) else b""
    return fourcc + struct.pack("<I", len(payload)) + payload + pad


def _write_webp_metadata(file_path: Path, meta: ImageProvenanceMetadata, xmp_bytes: bytes) -> bool:
    """Losslessly inject EXIF + XMP chunks into a RIFF WebP container without re-encoding image data."""
    try:
        raw = file_path.read_bytes()
        if len(raw) < 12 or raw[:4] != b"RIFF" or raw[8:12] != b"WEBP":
            return False

        chunks: list[tuple[bytes, bytes]] = []
        pos = 12
        n = len(raw)
        while pos + 8 <= n:
            fourcc = raw[pos : pos + 4]
            size = struct.unpack("<I", raw[pos + 4 : pos + 8])[0]
            data_start = pos + 8
            data_end = data_start + size
            if data_end > n:
                return False
            chunks.append((fourcc, raw[data_start:data_end]))
            pos = data_end + (size % 2)

        with Image.open(file_path) as img:
            width, height = img.size
            has_alpha = "A" in img.mode

        existing_flags = 0
        kept_chunks: list[tuple[bytes, bytes]] = []
        for fourcc, payload in chunks:
            if fourcc in (b"EXIF", b"XMP "):
                continue
            if fourcc == b"VP8X" and len(payload) >= 10:
                existing_flags = struct.unpack("<I", payload[:4])[0]
                continue
            if fourcc in (b"ALPH",):
                has_alpha = True
            kept_chunks.append((fourcc, payload))

        if any(cc == b"ICCP" for cc, _ in kept_chunks):
            existing_flags |= 0x20
        if has_alpha:
            existing_flags |= 0x10
        if any(cc == b"ANIM" for cc, _ in kept_chunks):
            existing_flags |= 0x02

        # Set EXIF (0x08) and XMP (0x04) feature flags in VP8X
        flags = existing_flags | 0x08 | 0x04
        w_minus_1 = max(0, width - 1)
        h_minus_1 = max(0, height - 1)
        vp8x_payload = (
            struct.pack("<I", flags)
            + w_minus_1.to_bytes(3, "little")
            + h_minus_1.to_bytes(3, "little")
        )

        # Preserve chunk ordering: VP8X -> ICCP (if any) -> media chunks -> EXIF -> XMP
        iccp_chunks = [c for c in kept_chunks if c[0] == b"ICCP"]
        media_chunks = [c for c in kept_chunks if c[0] != b"ICCP"]

        body = bytearray()
        body.extend(_riff_chunk(b"VP8X", vp8x_payload))
        for fourcc, payload in iccp_chunks + media_chunks:
            body.extend(_riff_chunk(fourcc, payload))

        exif_tiff = _build_exif_bytes(meta, raw_tiff_only=True)
        body.extend(_riff_chunk(b"EXIF", exif_tiff))
        body.extend(_riff_chunk(b"XMP ", xmp_bytes))

        out = b"RIFF" + struct.pack("<I", 4 + len(body)) + b"WEBP" + bytes(body)
        _atomic_write_bytes(file_path, out, ".webp")
        return True
    except Exception as exc:
        logger.debug("WebP lossless metadata write failed for %s: %s", file_path, exc)
        return False


def write_image_metadata(file_path: Path, meta: ImageProvenanceMetadata) -> bool:
    """Losslessly write standard XMP/EXIF/PNG provenance tags into PNG, JPEG, or WebP files."""
    if not file_path.is_file() or not meta.has_content:
        return False
    xmp_bytes = build_xmp_packet(meta)
    ext = file_path.suffix.lower()
    if ext == ".png":
        return _write_png_metadata(file_path, meta, xmp_bytes)
    if ext in (".jpg", ".jpeg"):
        return _write_jpeg_metadata(file_path, meta, xmp_bytes)
    if ext == ".webp":
        return _write_webp_metadata(file_path, meta, xmp_bytes)
    return False
