"""Fast filename source recognition for ACG conventions (Pixiv PID, drawn_by, booru IDs, Twitter, MD5)."""

from __future__ import annotations

import logging
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx

logger = logging.getLogger(__name__)

# Pixiv patterns
_PIXIV_STRICT_RE = re.compile(r"^(\d{6,11})_p(\d+)(?:_master\d+|_square\d+)?$", re.IGNORECASE)
_PIXIV_KEYWORD_RE = re.compile(
    r"(?:^|[_\-\s\[\(])(?:pid|pixiv|illust)[_\-=\s:#]*(\d{6,11})(?:[_\-]p(\d+))?",
    re.IGNORECASE,
)
_PIXIV_EMBEDDED_PAGE_RE = re.compile(r"(?:^|[\s_\-\[\(])(\d{6,11})_p(\d+)(?:$|[\s_\-\]\)\.])", re.IGNORECASE)

# Danbooru / Gelbooru drawn_by pattern
_DRAWN_BY_RE = re.compile(
    r"^(.*?)drawn_by_([a-zA-Z0-9_\-\.\(\)]+?)(?:__([0-9a-fA-F]{32}))?$",
    re.IGNORECASE,
)

# Source URL patterns for Danbooru origin canonicalization
_X_WEB_STATUS_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/i/web/status/(\d+)", re.IGNORECASE)
_X_STATUS_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})/status/(\d+)", re.IGNORECASE)
_X_PROFILE_RE = re.compile(r"https?://(?:www\.|mobile\.)?(?:x|twitter)\.com/([A-Za-z0-9_]{1,30})(?:[/?#]|$)", re.IGNORECASE)
_PIXIV_ARTWORK_URL_RE = re.compile(r"https?://(?:www\.)?pixiv\.net/(?:[a-z]{2}/)?artworks/(\d+)", re.IGNORECASE)
_PIXIV_LEGACY_URL_RE = re.compile(r"https?://(?:www\.)?pixiv\.net/member_illust\.php\?[^#]*\billust_id=(\d+)", re.IGNORECASE)
_PIXIV_CDN_URL_RE = re.compile(r"https?://i\.pximg\.net/.*/(\d{5,})_p\d+", re.IGNORECASE)
_DANBOORU_POST_URL_RE = re.compile(r"https?://(danbooru|safebooru)\.donmai\.us/posts/(\d+)", re.IGNORECASE)
_RESERVED_X_HANDLES = {"i", "home", "search", "explore", "intent", "hashtag", "settings"}

# Booru post ID patterns
_YANDERE_RE = re.compile(r"^yande\.re[\s_]+(\d+)(?:[\s_]+(.+))?$", re.IGNORECASE)
_KONACHAN_RE = re.compile(r"^Konachan\.(?:com|net)[\s\-_]+(\d+)(?:[\s\-_]+(.+))?$", re.IGNORECASE)
_BOORU_ID_RE = re.compile(r"^(danbooru|gelbooru|safebooru)[_\-\s]+(\d+)(?:[_\-\s]+(.+))?$", re.IGNORECASE)

# X / Twitter pattern (e.g. twitter_handle_1890123456789012345_1.jpg)
_TWITTER_RE = re.compile(
    r"(?:^|[_\-\s])(?:twitter|x)[_\-]+([A-Za-z0-9_]{1,15})[_\-]+(\d{15,20})(?:[_\-]\d+)?",
    re.IGNORECASE,
)

# Pure 32-char MD5 stem
_MD5_STEM_RE = re.compile(r"^[0-9a-fA-F]{32}$")


@dataclass(slots=True)
class FilenameClue:
    """Structured provenance hint extracted directly from an image filename."""

    matched: bool = False
    platform: str = ""
    pid: str = ""
    page_index: int | None = None
    artist: str = ""
    author_id: str = ""
    title: str = ""
    work: str = ""
    character: str = ""
    tags: list[str] = field(default_factory=list)
    md5: str = ""
    source_url: str = ""
    post_url: str = ""
    original_source_url: str = ""
    original_platform: str = ""
    note: str = ""
    high_confidence: bool = False

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> FilenameClue:
        if not data:
            return cls()
        valid = {f.name for f in cls.__dataclass_fields__.values()}
        return cls(**{k: v for k, v in data.items() if k in valid})


def parse_filename_clue(path_or_name: str | Path) -> FilenameClue:
    """Inspect a filename (without touching network) for ACG provenance clues."""
    stem = Path(path_or_name).stem.strip()
    if not stem:
        return FilenameClue()

    # 1. Strict Pixiv: 151703767_p0.png or 151703767_p0_master1200.jpg
    m = _PIXIV_STRICT_RE.match(stem)
    if m:
        pid, page = m.group(1), int(m.group(2))
        url = f"https://www.pixiv.net/artworks/{pid}"
        return FilenameClue(
            matched=True,
            platform="Pixiv",
            pid=pid,
            page_index=page,
            title=f"Pixiv #{pid} (p{page})",
            source_url=url,
            post_url=url,
            note=f"文件名直出 Pixiv PID={pid}, p{page}",
            high_confidence=True,
        )

    # 2. Explicit pid/pixiv/illust keyword: pid_151703767.jpg, [pixiv]151703767_p1.png
    m = _PIXIV_KEYWORD_RE.search(stem)
    if m:
        pid = m.group(1)
        page = int(m.group(2)) if m.group(2) is not None else None
        url = f"https://www.pixiv.net/artworks/{pid}"
        page_suffix = f" (p{page})" if page is not None else ""
        return FilenameClue(
            matched=True,
            platform="Pixiv",
            pid=pid,
            page_index=page,
            title=f"Pixiv #{pid}{page_suffix}",
            source_url=url,
            post_url=url,
            note=f"文件名关键字识别 Pixiv PID={pid}{page_suffix}",
            high_confidence=True,
        )

    # 3. Embedded <pid>_p<page> anywhere in filename (e.g. artist_151703767_p0.png)
    m = _PIXIV_EMBEDDED_PAGE_RE.search(stem)
    if m:
        pid, page = m.group(1), int(m.group(2))
        url = f"https://www.pixiv.net/artworks/{pid}"
        return FilenameClue(
            matched=True,
            platform="Pixiv",
            pid=pid,
            page_index=page,
            title=f"Pixiv #{pid} (p{page})",
            source_url=url,
            post_url=url,
            note=f"文件名嵌入 Pixiv PID={pid}, p{page}",
            high_confidence=True,
        )

    # 4. Danbooru drawn_by_<artist>(__<md5>)
    m = _DRAWN_BY_RE.match(stem)
    if m:
        prefix = m.group(1).strip("_ ")
        artist_tag = m.group(2).strip("_ ")
        md5_hex = (m.group(3) or "").lower()
        prefix_tags = [t.strip("_ ") for t in re.split(r"__+", prefix) if t.strip("_ ")]
        if len(prefix_tags) == 1 and "_" in prefix_tags[0] and not md5_hex:
            # Keep raw prefix tag if single block
            pass
        post_url = (
            f"https://danbooru.donmai.us/posts?md5={md5_hex}"
            if md5_hex
            else f"https://danbooru.donmai.us/posts?tags={quote(artist_tag)}"
        )
        return FilenameClue(
            matched=True,
            platform="Danbooru",
            artist=artist_tag,
            title=f"drawn_by {artist_tag}",
            tags=prefix_tags,
            md5=md5_hex,
            source_url=post_url,
            post_url=post_url,
            note=f"文件名 drawn_by 识别画师={artist_tag}" + (f", MD5={md5_hex[:8]}..." if md5_hex else ""),
            high_confidence=True,
        )

    # 5. Yande.re
    m = _YANDERE_RE.match(stem)
    if m:
        pid = m.group(1)
        raw_tags = (m.group(2) or "").strip()
        tags = [t for t in re.split(r"[\s]+", raw_tags) if t]
        url = f"https://yande.re/post/show/{pid}"
        return FilenameClue(
            matched=True,
            platform="Yande.re",
            pid=pid,
            title=f"yande.re #{pid}",
            tags=tags,
            source_url=url,
            post_url=url,
            note=f"文件名识别 Yande.re #{pid}",
            high_confidence=True,
        )

    # 6. Konachan
    m = _KONACHAN_RE.match(stem)
    if m:
        pid = m.group(1)
        raw_tags = (m.group(2) or "").strip()
        tags = [t for t in re.split(r"[\s]+", raw_tags) if t]
        url = f"https://konachan.com/post/show/{pid}"
        return FilenameClue(
            matched=True,
            platform="Konachan",
            pid=pid,
            title=f"Konachan #{pid}",
            tags=tags,
            source_url=url,
            post_url=url,
            note=f"文件名识别 Konachan #{pid}",
            high_confidence=True,
        )

    # 7. Danbooru / Gelbooru / Safebooru explicit prefix ID
    m = _BOORU_ID_RE.match(stem)
    if m:
        site = m.group(1).lower()
        pid = m.group(2)
        if site == "danbooru":
            url = f"https://danbooru.donmai.us/posts/{pid}"
        elif site == "safebooru":
            url = f"https://safebooru.donmai.us/posts/{pid}"
        else:
            url = f"https://gelbooru.com/index.php?page=post&s=view&id={pid}"
        return FilenameClue(
            matched=True,
            platform=site.capitalize(),
            pid=pid,
            title=f"{site} #{pid}",
            source_url=url,
            post_url=url,
            note=f"文件名识别 {site} #{pid}",
            high_confidence=True,
        )

    # 8. Twitter / X filename
    m = _TWITTER_RE.search(stem)
    if m:
        handle, tweet_id = m.group(1), m.group(2)
        url = f"https://x.com/{handle}/status/{tweet_id}"
        return FilenameClue(
            matched=True,
            platform="X/Twitter",
            pid=tweet_id,
            artist=f"@{handle}",
            author_id=handle,
            title=f"X/@{handle} ({tweet_id})",
            source_url=url,
            post_url=url,
            note=f"文件名识别 Twitter @{handle} / {tweet_id}",
            high_confidence=True,
        )

    # 9. Pure 32-hex MD5 filename (needs Danbooru MD5 API lookup to confirm)
    if _MD5_STEM_RE.match(stem):
        md5_hex = stem.lower()
        return FilenameClue(
            matched=True,
            platform="MD5",
            md5=md5_hex,
            post_url=f"https://danbooru.donmai.us/posts?md5={md5_hex}",
            note=f"疑似 32位 MD5 文件名 ({md5_hex[:8]}...)，待校验图站",
            high_confidence=False,
        )

    return FilenameClue()


def extract_danbooru_origin(post: dict[str, Any], fallback_host: str = "danbooru.donmai.us") -> dict[str, str]:
    """Extract canonical Pixiv / X original source, PID, author handle, and tags from a Danbooru post dict."""
    post_id = str(post.get("id") or "").strip()
    pixiv_id = str(post.get("pixiv_id") or "").strip()
    raw_source = str(post.get("source") or "").strip()
    artist = str(post.get("tag_string_artist") or "").strip().replace(" ", ", ")
    character = str(post.get("tag_string_character") or "").strip().replace(" ", ", ")
    work = str(post.get("tag_string_copyright") or "").strip().replace(" ", ", ")
    post_url = f"https://{fallback_host}/posts/{post_id}" if post_id else ""

    orig_url = ""
    orig_platform = ""
    pid = ""
    author_id = ""

    m_xweb = _X_WEB_STATUS_RE.search(raw_source)
    m_xstat = _X_STATUS_RE.search(raw_source)
    if m_xweb:
        tid = m_xweb.group(1)
        orig_url = f"https://x.com/i/status/{tid}"
        orig_platform = "X/Twitter"
        pid = tid
    elif m_xstat:
        handle, tid = m_xstat.group(1), m_xstat.group(2)
        orig_url = f"https://x.com/{handle}/status/{tid}"
        orig_platform = "X/Twitter"
        pid = tid
        if handle.lower() != "i":
            author_id = handle
    elif pixiv_id.isdigit():
        orig_url = f"https://www.pixiv.net/artworks/{pixiv_id}"
        orig_platform = "Pixiv"
        pid = pixiv_id
    elif raw_source.lower().startswith(("http://", "https://")) and "donmai.us" not in raw_source.lower():
        for regex in (_PIXIV_ARTWORK_URL_RE, _PIXIV_LEGACY_URL_RE, _PIXIV_CDN_URL_RE):
            pm = regex.search(raw_source)
            if pm:
                pid = pm.group(1)
                orig_url = f"https://www.pixiv.net/artworks/{pid}"
                orig_platform = "Pixiv"
                break
        if not orig_url:
            xm_prof = _X_PROFILE_RE.search(raw_source)
            if xm_prof and xm_prof.group(1).lower() not in _RESERVED_X_HANDLES:
                handle = xm_prof.group(1)
                orig_url = f"https://x.com/{handle}"
                orig_platform = "X/Twitter"
                author_id = handle
        if not orig_url:
            orig_url = raw_source
            low = raw_source.lower()
            if "yande.re" in low:
                orig_platform = "Yande.re"
            elif "konachan" in low:
                orig_platform = "Konachan"
            elif "gelbooru" in low:
                orig_platform = "Gelbooru"
            elif "bilibili.com" in low:
                orig_platform = "Bilibili"
            elif "artstation.com" in low:
                orig_platform = "ArtStation"

    return {
        "post_id": post_id,
        "post_url": post_url,
        "original_source_url": orig_url,
        "original_platform": orig_platform,
        "pid": pid,
        "author_id": author_id,
        "artist": artist,
        "work": work,
        "character": character,
    }


async def fetch_pixiv_ajax_meta(client: httpx.AsyncClient, pid: str) -> dict[str, str]:
    """Fetch userId, userName, and illustTitle from Pixiv's public ajax endpoint."""
    if not pid or not pid.isdigit():
        return {}
    resp = await client.get(
        f"https://www.pixiv.net/ajax/illust/{pid}",
        headers={"User-Agent": "Mozilla/5.0", "Referer": "https://www.pixiv.net/"},
    )
    if resp.status_code != 200:
        return {}
    data = resp.json()
    body = data.get("body") or {}
    if data.get("error") or not isinstance(body, dict):
        return {}
    return {
        "author_id": str(body.get("userId") or "").strip(),
        "artist": str(body.get("userName") or "").strip(),
        "title": str(body.get("illustTitle") or "").strip(),
    }


async def enrich_danbooru_post_url(
    url: str,
    proxy_url: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, str] | None:
    """Resolve a Danbooru / Safebooru post URL into its original X/Pixiv source link and artist metadata."""
    m = _DANBOORU_POST_URL_RE.search(url or "")
    if not m:
        return None
    sub, post_id = m.group(1).lower(), m.group(2)
    hosts = ["safebooru.donmai.us", "danbooru.donmai.us"] if sub == "safebooru" else ["danbooru.donmai.us", "safebooru.donmai.us"]

    owns_client = client is None
    if owns_client:
        kwargs: dict[str, Any] = {
            "timeout": 8.0,
            "follow_redirects": True,
            "headers": {"User-Agent": "AcgImageTracer-PC/1.0"},
        }
        if proxy_url.strip():
            kwargs["proxy"] = proxy_url.strip()
        client = httpx.AsyncClient(**kwargs)

    try:
        origin: dict[str, str] | None = None
        for host in hosts:
            try:
                resp = await client.get(f"https://{host}/posts/{post_id}.json")
                if resp.status_code == 200:
                    post = resp.json()
                    if isinstance(post, dict) and post.get("id"):
                        origin = extract_danbooru_origin(post, fallback_host=host)
                        break
            except Exception:
                continue

        if origin is None:
            return None

        if origin["original_platform"] == "Pixiv" and origin["pid"].isdigit() and not origin["author_id"]:
            try:
                pix = await fetch_pixiv_ajax_meta(client, origin["pid"])
                if pix.get("author_id"):
                    origin["author_id"] = pix["author_id"]
                if not origin["artist"] and pix.get("artist"):
                    origin["artist"] = pix["artist"]
                if pix.get("title"):
                    origin["title"] = pix["title"]
            except Exception:
                pass
        return origin
    finally:
        if owns_client and client is not None:
            await client.aclose()


async def enrich_filename_clue(clue: FilenameClue, proxy_url: str = "") -> FilenameClue:
    """
    Optionally enrich Pixiv PID, Danbooru/Safebooru post, or MD5 filename clues with
    original X/Pixiv source links, artist/character/work metadata, and author user IDs.
    """
    if not clue.matched:
        return clue

    kwargs: dict[str, Any] = {
        "timeout": 8.0,
        "follow_redirects": True,
        "headers": {"User-Agent": "AcgImageTracer-PC/1.0"},
    }
    if proxy_url.strip():
        kwargs["proxy"] = proxy_url.strip()

    try:
        async with httpx.AsyncClient(**kwargs) as client:
            if clue.md5:
                for base_host in ("safebooru.donmai.us", "danbooru.donmai.us"):
                    resp = await client.get(f"https://{base_host}/posts.json", params={"tags": f"md5:{clue.md5}", "limit": 1})
                    if resp.status_code == 200:
                        posts = resp.json()
                        if isinstance(posts, list) and posts:
                            origin = extract_danbooru_origin(posts[0], fallback_host=base_host)
                            author_id = origin["author_id"] or clue.author_id
                            artist = origin["artist"] or clue.artist
                            title = clue.title or (f"Danbooru #{origin['post_id']}" if origin["post_id"] else "")
                            if origin["original_platform"] == "Pixiv" and origin["pid"].isdigit() and not author_id:
                                pix = await fetch_pixiv_ajax_meta(client, origin["pid"])
                                author_id = pix.get("author_id") or author_id
                                artist = artist or pix.get("artist") or ""
                                if pix.get("title"):
                                    title = pix["title"]
                            post_url = origin["post_url"] or clue.post_url
                            resolved_src = origin["original_source_url"] or post_url
                            return FilenameClue(
                                matched=True,
                                platform="Danbooru" if clue.platform == "MD5" else clue.platform,
                                pid=origin["pid"] or origin["post_id"] or clue.pid,
                                page_index=clue.page_index,
                                artist=artist,
                                author_id=author_id,
                                title=title,
                                work=origin["work"],
                                character=origin["character"],
                                tags=clue.tags,
                                md5=clue.md5,
                                source_url=resolved_src,
                                post_url=post_url,
                                original_source_url=origin["original_source_url"],
                                original_platform=origin["original_platform"],
                                note=f"{clue.note} (已通过 Danbooru MD5 补全元数据)",
                                high_confidence=True,
                            )

            if clue.platform in ("Danbooru", "Safebooru") and clue.pid:
                target_host = "safebooru.donmai.us" if clue.platform == "Safebooru" else "danbooru.donmai.us"
                origin = await enrich_danbooru_post_url(
                    f"https://{target_host}/posts/{clue.pid}",
                    client=client,
                )
                if origin is not None:
                    resolved_pid = (
                        origin["pid"]
                        if origin["original_platform"] in ("Pixiv", "X/Twitter") and origin["pid"]
                        else clue.pid
                    )
                    return FilenameClue(
                        matched=True,
                        platform=clue.platform,
                        pid=resolved_pid,
                        page_index=clue.page_index,
                        artist=clue.artist or origin["artist"],
                        author_id=origin["author_id"] or clue.author_id,
                        title=origin.get("title") or clue.title,
                        work=origin["work"] or clue.work,
                        character=origin["character"] or clue.character,
                        tags=clue.tags,
                        md5=clue.md5,
                        source_url=origin["original_source_url"] or clue.source_url,
                        post_url=origin["post_url"] or clue.post_url,
                        original_source_url=origin["original_source_url"],
                        original_platform=origin["original_platform"],
                        note=f"{clue.note} (已提取 {origin['original_platform'] or '图站'} 元数据)",
                        high_confidence=True,
                    )

            if clue.platform == "Pixiv" and clue.pid:
                artist = clue.artist
                author_id = clue.author_id
                work = clue.work
                character = clue.character
                title = clue.title
                enriched = False

                if not artist or not work or not character:
                    for base_host in ("safebooru.donmai.us", "danbooru.donmai.us"):
                        resp = await client.get(
                            f"https://{base_host}/posts.json",
                            params={"tags": f"pixiv:{clue.pid}", "limit": 1},
                        )
                        if resp.status_code == 200:
                            posts = resp.json()
                            if isinstance(posts, list) and posts:
                                origin = extract_danbooru_origin(posts[0], fallback_host=base_host)
                                if origin["artist"] or origin["character"] or origin["work"]:
                                    artist = artist or origin["artist"]
                                    work = work or origin["work"]
                                    character = character or origin["character"]
                                    enriched = True
                                    break

                if not author_id or not artist or title.startswith("Pixiv #"):
                    pix = await fetch_pixiv_ajax_meta(client, clue.pid)
                    if pix:
                        author_id = pix.get("author_id") or author_id
                        artist = pix.get("artist") or artist
                        if pix.get("title"):
                            title = pix["title"]
                        enriched = True

                if enriched:
                    return FilenameClue(
                        matched=True,
                        platform="Pixiv",
                        pid=clue.pid,
                        page_index=clue.page_index,
                        artist=artist,
                        author_id=author_id,
                        title=title,
                        work=work,
                        character=character,
                        tags=clue.tags,
                        source_url=clue.source_url,
                        post_url=clue.post_url,
                        note=f"{clue.note} (已补全画师与 ID)",
                        high_confidence=True,
                    )
    except Exception as exc:
        logger.debug("Filename metadata enrichment skipped for %s: %s", clue.pid or clue.md5, exc)

    return clue
