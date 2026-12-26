"""HD original image resolver & downloader with safe backup replacement."""

from __future__ import annotations

import logging
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
from PIL import Image

from .engines.fast_engines import USER_AGENT
from .organizer import ps_quote
from .social_accounts import normalize_pixiv_phpsessid

logger = logging.getLogger(__name__)

_DANBOORU_POST_RE = re.compile(r"(danbooru|safebooru)\.donmai\.us/posts/(\d+)", re.IGNORECASE)
_DANBOORU_MD5_RE = re.compile(r"md5=([0-9a-fA-F]{32})", re.IGNORECASE)
_YANDERE_POST_RE = re.compile(r"yande\.re/post/show/(\d+)", re.IGNORECASE)
_KONACHAN_POST_RE = re.compile(r"konachan\.(?:com|net)/post/show/(\d+)", re.IGNORECASE)
_GELBOORU_POST_RE = re.compile(r"gelbooru\.com/.*[?&]id=(\d+)", re.IGNORECASE)
_PIXIV_ARTWORK_RE = re.compile(r"pixiv\.net/(?:artworks/|member_illust\.php\?.*illust_id=)(\d+)", re.IGNORECASE)


@dataclass(slots=True)
class HdImageCandidate:
    platform: str
    image_url: str
    referer: str = ""
    width: int = 0
    height: int = 0
    suggested_name: str = ""


@dataclass(slots=True)
class HdDownloadResult:
    ok: bool
    message: str
    saved_path: str = ""
    backup_path: str = ""
    undo_script_path: str = ""
    remote_width: int = 0
    remote_height: int = 0
    replaced: bool = False


def parse_hd_target(
    source_url: str = "",
    post_url: str = "",
    md5: str = "",
    pid: str = "",
) -> tuple[str, str, str]:
    """Identify (site_kind, identifier, extra_host) from candidate URLs or clues."""
    for raw in (source_url, post_url):
        url = (raw or "").strip()
        if not url:
            continue
        m = _DANBOORU_POST_RE.search(url)
        if m:
            return "danbooru", m.group(2), f"https://{m.group(1).lower()}.donmai.us"
        m = _YANDERE_POST_RE.search(url)
        if m:
            return "yandere", m.group(1), "https://yande.re"
        m = _KONACHAN_POST_RE.search(url)
        if m:
            return "konachan", m.group(1), "https://konachan.com"
        m = _GELBOORU_POST_RE.search(url)
        if m:
            return "gelbooru", m.group(1), "https://gelbooru.com"
        m = _PIXIV_ARTWORK_RE.search(url)
        if m:
            return "pixiv", m.group(1), "https://www.pixiv.net"
        m = _DANBOORU_MD5_RE.search(url)
        if m:
            return "danbooru_md5", m.group(1).lower(), "https://safebooru.donmai.us"

    if md5.strip():
        return "danbooru_md5", md5.strip().lower(), "https://safebooru.donmai.us"
    if pid.strip().isdigit() and len(pid.strip()) >= 6 and "pixiv" in f"{source_url} {post_url}".lower():
        return "pixiv", pid.strip(), "https://www.pixiv.net"
    return "", "", ""


async def resolve_hd_image_info(
    source_url: str = "",
    post_url: str = "",
    md5: str = "",
    pid: str = "",
    page_index: int | None = None,
    proxy_url: str = "",
    pixiv_phpsessid: str = "",
) -> HdImageCandidate | None:
    """Resolve direct highest-resolution file_url for Danbooru/Yande.re/Konachan/Gelbooru/Pixiv."""
    site_kind, ident, host = parse_hd_target(source_url=source_url, post_url=post_url, md5=md5, pid=pid)
    if not site_kind:
        return None

    kwargs: dict[str, Any] = {
        "timeout": 12.0,
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()

    async with httpx.AsyncClient(**kwargs) as client:
        try:
            if site_kind == "danbooru":
                resp = await client.get(f"{host}/posts/{ident}.json")
                if resp.status_code == 200:
                    data = resp.json()
                    if isinstance(data, dict) and data.get("file_url"):
                        url = str(data["file_url"])
                        return HdImageCandidate(
                            platform="Danbooru",
                            image_url=url,
                            width=int(data.get("image_width") or 0),
                            height=int(data.get("image_height") or 0),
                            suggested_name=Path(urlparse(url).path).name or f"danbooru_{ident}.jpg",
                        )

            elif site_kind == "danbooru_md5":
                for base in ("https://safebooru.donmai.us/posts.json", "https://danbooru.donmai.us/posts.json"):
                    resp = await client.get(base, params={"tags": f"md5:{ident}", "limit": 1})
                    if resp.status_code == 200:
                        posts = resp.json()
                        if isinstance(posts, list) and posts and posts[0].get("file_url"):
                            p = posts[0]
                            url = str(p["file_url"])
                            return HdImageCandidate(
                                platform="Danbooru",
                                image_url=url,
                                width=int(p.get("image_width") or 0),
                                height=int(p.get("image_height") or 0),
                                suggested_name=Path(urlparse(url).path).name or f"{ident}.jpg",
                            )

            elif site_kind in ("yandere", "konachan"):
                resp = await client.get(f"{host}/post.json", params={"tags": f"id:{ident}"})
                if resp.status_code == 200:
                    posts = resp.json()
                    if isinstance(posts, list) and posts and posts[0].get("file_url"):
                        p = posts[0]
                        url = str(p["file_url"])
                        return HdImageCandidate(
                            platform="Yande.re" if site_kind == "yandere" else "Konachan",
                            image_url=url,
                            referer=f"{host}/",
                            width=int(p.get("width") or 0),
                            height=int(p.get("height") or 0),
                            suggested_name=Path(urlparse(url).path).name or f"{site_kind}_{ident}.jpg",
                        )

            elif site_kind == "gelbooru":
                resp = await client.get(
                    "https://gelbooru.com/index.php",
                    params={"page": "dapi", "s": "post", "q": "index", "json": 1, "id": ident},
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    posts = payload.get("post") if isinstance(payload, dict) else None
                    if isinstance(posts, list) and posts and posts[0].get("file_url"):
                        p = posts[0]
                        url = str(p["file_url"])
                        return HdImageCandidate(
                            platform="Gelbooru",
                            image_url=url,
                            referer="https://gelbooru.com/",
                            width=int(p.get("width") or 0),
                            height=int(p.get("height") or 0),
                            suggested_name=Path(urlparse(url).path).name or f"gelbooru_{ident}.jpg",
                        )

            elif site_kind == "pixiv":
                pix_headers = {"Referer": f"https://www.pixiv.net/artworks/{ident}"}
                sess = normalize_pixiv_phpsessid(pixiv_phpsessid)
                if sess:
                    pix_headers["Cookie"] = f"PHPSESSID={sess}"
                resp = await client.get(
                    f"https://www.pixiv.net/ajax/illust/{ident}/pages",
                    headers=pix_headers,
                )
                if resp.status_code == 200:
                    payload = resp.json()
                    pages = payload.get("body") if isinstance(payload, dict) else None
                    if isinstance(pages, list) and pages:
                        idx = max(0, page_index or 0)
                        if idx >= len(pages):
                            idx = 0
                        entry = pages[idx] or {}
                        urls = entry.get("urls") or {}
                        orig_url = str(urls.get("original") or urls.get("regular") or "")
                        if orig_url:
                            return HdImageCandidate(
                                platform="Pixiv",
                                image_url=orig_url,
                                referer="https://www.pixiv.net/",
                                width=int(entry.get("width") or 0),
                                height=int(entry.get("height") or 0),
                                suggested_name=Path(urlparse(orig_url).path).name or f"{ident}_p{idx}.png",
                            )
        except Exception as exc:
            logger.debug("HD metadata resolve failed (%s/%s): %s", site_kind, ident, exc)
    return None


async def download_hd_image(
    candidate: HdImageCandidate,
    local_path: Path,
    dest_dir: Path,
    proxy_url: str = "",
    replace_original: bool = False,
) -> HdDownloadResult:
    """Download resolved HD original image, optionally safely replacing blurry local image."""
    headers = {"User-Agent": USER_AGENT}
    if candidate.referer:
        headers["Referer"] = candidate.referer

    kwargs: dict[str, Any] = {
        "timeout": 45.0,
        "follow_redirects": True,
        "headers": headers,
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()

    try:
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(candidate.image_url)
        if resp.status_code >= 400 or not resp.content:
            return HdDownloadResult(ok=False, message=f"下载失败: HTTP {resp.status_code}")

        data = resp.content
        import io

        with Image.open(io.BytesIO(data)) as remote_img:
            rw, rh = remote_img.size
            fmt = (remote_img.format or "PNG").lower()
    except Exception as exc:
        return HdDownloadResult(ok=False, message=f"原图下载或解码失败: {exc}")

    lw, lh = 0, 0
    if local_path.is_file():
        try:
            with Image.open(local_path) as local_img:
                lw, lh = local_img.size
        except Exception:
            pass

    if replace_original and local_path.is_file():
        if lw * lh > 0 and rw * rh <= lw * lh:
            # Save alongside in _hd_originals instead of downgrading or overwriting equal image
            replace_original = False

    if replace_original and local_path.is_file():
        backup_dir = local_path.parent / "_replaced_backup"
        backup_dir.mkdir(parents=True, exist_ok=True)
        backup_path = backup_dir / local_path.name
        if backup_path.exists():
            backup_path = backup_dir / f"{local_path.stem}_{abs(hash(candidate.image_url)) % 10000}{local_path.suffix}"
        shutil.move(str(local_path), str(backup_path))

        new_ext = f".{ 'jpg' if fmt == 'jpeg' else fmt }"
        target_path = local_path.with_suffix(new_ext)
        target_path.write_bytes(data)

        undo_script = backup_dir / "undo_replace.ps1"
        header = "# PowerShell 一键恢复原图脚本\n$ErrorActionPreference = 'Stop'\n"
        cmd = (
            f"if (Test-Path -LiteralPath {ps_quote(backup_path)}) {{ "
            f"Remove-Item -Force -ErrorAction SilentlyContinue -LiteralPath {ps_quote(target_path)}; "
            f"Move-Item -Force -LiteralPath {ps_quote(backup_path)} -Destination {ps_quote(local_path)} }}\n"
        )
        prev = undo_script.read_text(encoding="utf-8-sig") if undo_script.is_file() else header
        undo_script.write_text(prev + cmd, encoding="utf-8-sig")
        return HdDownloadResult(
            ok=True,
            message=f"已替换为高清原图 ({rw}x{rh})，原图已备份至 {backup_dir.name}",
            saved_path=str(target_path),
            backup_path=str(backup_path),
            undo_script_path=str(undo_script),
            remote_width=rw,
            remote_height=rh,
            replaced=True,
        )

    hd_dir = dest_dir / "_hd_originals"
    hd_dir.mkdir(parents=True, exist_ok=True)
    name = candidate.suggested_name or f"{local_path.stem}_hd.{ 'jpg' if fmt == 'jpeg' else fmt }"
    save_path = hd_dir / name
    if save_path.exists():
        save_path = hd_dir / f"{save_path.stem}_{rw}x{rh}{save_path.suffix}"
    save_path.write_bytes(data)
    return HdDownloadResult(
        ok=True,
        message=f"高清原图 ({rw}x{rh}) 已保存至 {save_path}",
        saved_path=str(save_path),
        remote_width=rw,
        remote_height=rh,
        replaced=False,
    )
