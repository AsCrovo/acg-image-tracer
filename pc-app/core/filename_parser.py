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
    title: str = ""
    work: str = ""
    character: str = ""
    tags: list[str] = field(default_factory=list)
    md5: str = ""
    source_url: str = ""
    post_url: str = ""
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


async def enrich_filename_clue(clue: FilenameClue, proxy_url: str = "") -> FilenameClue:
    """
    Optionally enrich Pixiv PID or Danbooru MD5 filename clues with artist/character/work
    metadata using lightweight JSON endpoints (consumes zero reverse-image search quota).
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
                for base in ("https://safebooru.donmai.us/posts.json", "https://danbooru.donmai.us/posts.json"):
                    resp = await client.get(base, params={"tags": f"md5:{clue.md5}", "limit": 1})
                    if resp.status_code == 200:
                        posts = resp.json()
                        if isinstance(posts, list) and posts:
                            post = posts[0]
                            post_id = post.get("id")
                            pixiv_id = post.get("pixiv_id")
                            artist = post.get("tag_string_artist", "").replace(" ", ", ") or clue.artist
                            char = post.get("tag_string_character", "").replace(" ", ", ")
                            work = post.get("tag_string_copyright", "").replace(" ", ", ")
                            src = post.get("source") or ""
                            if pixiv_id and not src:
                                src = f"https://www.pixiv.net/artworks/{pixiv_id}"
                            post_url = f"https://danbooru.donmai.us/posts/{post_id}" if post_id else clue.post_url
                            return FilenameClue(
                                matched=True,
                                platform="Danbooru" if clue.platform == "MD5" else clue.platform,
                                pid=str(pixiv_id or post_id or clue.pid),
                                page_index=clue.page_index,
                                artist=artist,
                                title=clue.title or f"Danbooru #{post_id}",
                                work=work,
                                character=char,
                                tags=clue.tags,
                                md5=clue.md5,
                                source_url=src or post_url,
                                post_url=post_url,
                                note=f"{clue.note} (已通过 Danbooru MD5 补全元数据)",
                                high_confidence=True,
                            )

            if clue.platform == "Pixiv" and clue.pid and not clue.artist:
                # 1) Try Danbooru pixiv:<pid> index first (fast, includes character/copyright)
                for base in ("https://safebooru.donmai.us/posts.json", "https://danbooru.donmai.us/posts.json"):
                    resp = await client.get(base, params={"tags": f"pixiv:{clue.pid}", "limit": 1})
                    if resp.status_code == 200:
                        posts = resp.json()
                        if isinstance(posts, list) and posts:
                            post = posts[0]
                            artist = post.get("tag_string_artist", "").replace(" ", ", ")
                            char = post.get("tag_string_character", "").replace(" ", ", ")
                            work = post.get("tag_string_copyright", "").replace(" ", ", ")
                            if artist or char or work:
                                return FilenameClue(
                                    matched=True,
                                    platform="Pixiv",
                                    pid=clue.pid,
                                    page_index=clue.page_index,
                                    artist=artist,
                                    title=clue.title,
                                    work=work,
                                    character=char,
                                    tags=clue.tags,
                                    source_url=clue.source_url,
                                    post_url=clue.post_url,
                                    note=f"{clue.note} (已补全画师/角色)",
                                    high_confidence=True,
                                )

                # 2) Fallback to Pixiv public ajax metadata endpoint
                resp = await client.get(
                    f"https://www.pixiv.net/ajax/illust/{clue.pid}",
                    headers={
                        "User-Agent": "Mozilla/5.0",
                        "Referer": "https://www.pixiv.net/",
                    },
                )
                if resp.status_code == 200:
                    data = resp.json()
                    body = data.get("body") or {}
                    if not data.get("error") and isinstance(body, dict):
                        user_name = str(body.get("userName") or "").strip()
                        illust_title = str(body.get("illustTitle") or "").strip()
                        if user_name or illust_title:
                            return FilenameClue(
                                matched=True,
                                platform="Pixiv",
                                pid=clue.pid,
                                page_index=clue.page_index,
                                artist=user_name,
                                title=illust_title or clue.title,
                                work=clue.work,
                                character=clue.character,
                                tags=clue.tags,
                                source_url=clue.source_url,
                                post_url=clue.post_url,
                                note=f"{clue.note} (已从 Pixiv 补全画师与标题)",
                                high_confidence=True,
                            )
    except Exception as exc:
        logger.debug("Filename metadata enrichment skipped for %s: %s", clue.pid or clue.md5, exc)

    return clue
