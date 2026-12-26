"""Safe HTTP/HTTPS image URL fetcher with SSRF guards, Referer hints, and streaming size cap."""

from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import time
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from PIL import Image

from .engines.fast_engines import USER_AGENT

DEFAULT_MAX_URL_IMAGE_BYTES = 30 * 1024 * 1024  # 30 MB
_MAX_REDIRECTS = 5
_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9._\-]+")
_CONTENT_TYPE_EXT_MAP = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
    "image/bmp": ".bmp",
}
_VALID_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp"}


def is_image_url(raw: str) -> bool:
    """Return True when *raw* looks like a single HTTP/HTTPS URL."""
    text = (raw or "").strip()
    if not text or any(ch.isspace() for ch in text):
        return False
    parsed = urlparse(text)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.hostname)


def infer_referer_for_url(url: str) -> str:
    """Return common anti-hotlink Referer header for popular ACG image hosts."""
    host = (urlparse(url).hostname or "").lower()
    if host.endswith("pximg.net") or host.endswith("pixiv.net"):
        return "https://www.pixiv.net/"
    if host.endswith("twimg.com") or host.endswith("x.com") or host.endswith("twitter.com"):
        return "https://x.com/"
    if host.endswith("hdslb.com") or host.endswith("bilibili.com"):
        return "https://www.bilibili.com/"
    if host.endswith("yande.re"):
        return "https://yande.re/"
    if host.endswith("konachan.com") or host.endswith("konachan.net"):
        return f"https://{host}/"
    if host.endswith("gelbooru.com"):
        return "https://gelbooru.com/"
    if host.endswith("donmai.us"):
        return f"https://{host}/"
    return ""


def _is_blocked_ip(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def _check_host_public(host: str, port: int) -> None:
    clean_host = (host or "").strip().rstrip(".").lower()
    if not clean_host:
        raise ValueError("图片链接缺少有效主机名")
    if clean_host in ("localhost", "localhost.localdomain") or clean_host.endswith(".local"):
        raise ValueError(f"出于安全考虑，禁止访问本地/内网地址: {clean_host}")
    try:
        literal = ipaddress.ip_address(clean_host)
    except ValueError:
        literal = None
    if literal is not None:
        if _is_blocked_ip(literal):
            raise ValueError(f"出于安全考虑，禁止访问私有或回环 IP: {literal}")
        return
    try:
        infos = socket.getaddrinfo(clean_host, port, type=socket.SOCK_STREAM)
    except OSError:
        # Let httpx surface a clearer network/proxy error (especially when using an HTTP proxy).
        return
    for info in infos:
        sockaddr = info[4]
        if not sockaddr:
            continue
        addr_str = sockaddr[0]
        try:
            resolved_ip = ipaddress.ip_address(addr_str)
        except ValueError:
            continue
        if _is_blocked_ip(resolved_ip):
            raise ValueError(f"出于安全考虑，目标域名解析到内网/保留地址: {resolved_ip}")


def validate_public_http_url(url: str) -> str:
    """Validate that *url* is HTTP/HTTPS and does not target local/private networks."""
    clean = (url or "").strip()
    if not is_image_url(clean):
        raise ValueError("请输入有效的 http:// 或 https:// 图片链接")
    parsed = urlparse(clean)
    scheme = parsed.scheme.lower()
    if scheme not in ("http", "https"):
        raise ValueError("仅支持 http:// 或 https:// 图片链接")
    host = parsed.hostname or ""
    port = parsed.port or (443 if scheme == "https" else 80)
    if parsed.username or parsed.password:
        raise ValueError("不支持包含用户名/密码的图片链接")
    _check_host_public(host, port)
    return clean


def _derive_safe_filename(url: str, content_type: str) -> str:
    parsed = urlparse(url)
    raw_name = Path(parsed.path).name
    ct_base = content_type.split(";", 1)[0].strip().lower()
    inferred_ext = _CONTENT_TYPE_EXT_MAP.get(ct_base, "")

    stem = ""
    ext = ""
    if raw_name:
        p = Path(raw_name)
        stem = _SAFE_NAME_RE.sub("_", p.stem).strip("._-")[:80]
        if p.suffix.lower() in _VALID_IMAGE_EXTS:
            ext = p.suffix.lower()

    if not ext:
        ext = inferred_ext or ".jpg"
    if not stem:
        stem = f"url_{int(time.time() * 1000)}"
    return f"url_{stem}{ext}"


def _verify_image_file(path: Path) -> None:
    try:
        with Image.open(path) as img:
            img.verify()
    except Exception as exc:
        path.unlink(missing_ok=True)
        raise ValueError(f"下载的内容不是有效的图片文件: {exc}") from exc


async def download_image_from_url(
    url: str,
    cache_dir: Path,
    *,
    proxy_url: str = "",
    max_bytes: int = DEFAULT_MAX_URL_IMAGE_BYTES,
    timeout_sec: float = 25.0,
    max_cached_files: int = 50,
    check_public_ip: bool = True,
) -> Path:
    """Stream-download an image URL safely to *cache_dir* with SSRF checks and size/type limits."""
    current_url = validate_public_http_url(url) if check_public_ip else url.strip()
    if not is_image_url(current_url):
        raise ValueError("请输入有效的 http:// 或 https:// 图片链接")

    cache_dir.mkdir(parents=True, exist_ok=True)
    for stale in sorted(cache_dir.glob("url_*"), key=lambda p: p.stat().st_mtime, reverse=True)[max_cached_files:]:
        stale.unlink(missing_ok=True)

    kwargs: dict[str, Any] = {
        "timeout": timeout_sec,
        "follow_redirects": False,
        "headers": {"User-Agent": USER_AGENT},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()

    tmp_path: Path | None = None
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            for _hop in range(_MAX_REDIRECTS + 1):
                if check_public_ip:
                    current_url = validate_public_http_url(current_url)
                headers: dict[str, str] = {"User-Agent": USER_AGENT}
                referer = infer_referer_for_url(current_url)
                if referer:
                    headers["Referer"] = referer

                async with client.stream("GET", current_url, headers=headers) as resp:
                    if resp.status_code in (301, 302, 303, 307, 308):
                        loc = resp.headers.get("location", "").strip()
                        if not loc:
                            raise ValueError(f"图片链接重定向缺少目标地址 (HTTP {resp.status_code})")
                        current_url = urljoin(current_url, loc)
                        continue
                    if resp.status_code >= 400:
                        raise ValueError(f"下载图片失败: HTTP {resp.status_code}")

                    content_len_raw = resp.headers.get("content-length")
                    if content_len_raw:
                        try:
                            if int(content_len_raw) > max_bytes:
                                mb = max_bytes // (1024 * 1024)
                                raise ValueError(f"图片体积超过限制（最大 {mb} MB）")
                        except ValueError as exc:
                            if "超过限制" in str(exc):
                                raise

                    content_type = (resp.headers.get("content-type") or "").split(";", 1)[0].strip().lower()
                    if content_type and not (
                        content_type.startswith("image/")
                        or content_type == "application/octet-stream"
                    ):
                        raise ValueError(f"链接返回非图片类型 ({content_type})，请粘贴图片直链")

                    filename = _derive_safe_filename(current_url, content_type)
                    target_path = cache_dir / filename
                    if target_path.exists():
                        target_path = cache_dir / f"{target_path.stem}_{int(time.time() * 1000)}{target_path.suffix}"
                    tmp_path = target_path.with_suffix(target_path.suffix + ".part")

                    written = 0
                    with tmp_path.open("wb") as fh:
                        async for chunk in resp.aiter_bytes(65536):
                            written += len(chunk)
                            if written > max_bytes:
                                mb = max_bytes // (1024 * 1024)
                                raise ValueError(f"图片体积超过限制（最大 {mb} MB）")
                            fh.write(chunk)
                    if written == 0:
                        raise ValueError("下载到的图片内容为空")

                    await asyncio.to_thread(_verify_image_file, tmp_path)
                    tmp_path.replace(target_path)
                    tmp_path = None
                    return target_path

            raise ValueError("图片链接重定向次数过多")
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
