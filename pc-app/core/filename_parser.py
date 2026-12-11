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
_GELBOORU_POST_URL_RE = re.compile(r"https?://(?:www\.)?gelbooru\.com/index\.php\?(?:[^#]*\bpage=post\b[^#]*)?[^#]*\bid=(\d+)", re.IGNORECASE)
_GELBOORU_ANY_POST_URL_RE = re.compile(r"https?://(?:www\.)?gelbooru\.com/\S*\bid=(\d+)", re.IGNORECASE)
_YANDERE_POST_URL_RE = re.compile(r"https?://yande\.re/post/show/(\d+)", re.IGNORECASE)
_KONACHAN_POST_URL_RE = re.compile(r"https?://konachan\.(?:com|net)/post/show/(\d+)", re.IGNORECASE)
_BOORU_SELF_HOSTS = ("donmai.us", "gelbooru.com", "yande.re", "konachan.com", "konachan.net")
_HTML_LI_BLOCK_RE = re.compile(r"<li\b([^>]*)>(.*?)</li>", re.IGNORECASE | re.DOTALL)
_HTML_HREF_RE = re.compile(r"href\s*=\s*[\"']([^\"']*)[\"']", re.IGNORECASE)
_HTML_TAGS_QUERY_RE = re.compile(r"[?&]tags=([^&\"'>]+)", re.IGNORECASE)
_HTML_PLAIN_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_HTML_BREAK_TAG_RE = re.compile(r"<\s*(?:br|/p|/li|/div|/tr)\s*/?>", re.IGNORECASE)
_HTML_TAG_RE = re.compile(r"<[^>]*>")
_HTML_ENTITY_RE = re.compile(r"&#([0-9]+|[xX][0-9A-Fa-f]+);")
_HTML_BASIC_ENTITIES = (
    ("&lt;", "<"),
    ("&gt;", ">"),
    ("&quot;", '"'),
    ("&#39;", "'"),
    ("&#x27;", "'"),
    ("&apos;", "'"),
    ("&nbsp;", " "),
    ("&amp;", "&"),
)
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


def _booru_family(host: str) -> tuple[str, ...]:
    """Hosts that count as "the same booru" for self-link exclusion."""
    low = (host or "").strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    if not low:
        return _BOORU_SELF_HOSTS
    if low.endswith("donmai.us"):
        return ("donmai.us",)
    if low.endswith("konachan.com") or low.endswith("konachan.net"):
        return ("konachan.com", "konachan.net")
    return (low,)


def _is_booru_self_link(raw_source: str, self_host: str = "") -> bool:
    """True when the source URL points back at the *same* booru instead of the original artist page.

    Cross-booru links (a Gelbooru post whose ``Source:`` is a Danbooru post) are kept so
    ``_follow_origin_one_hop`` can follow them to the real X/Twitter or Pixiv origin.
    """
    low = (raw_source or "").lower()
    return any(host and host in low for host in _booru_family(self_host))


def canonicalize_origin_source(raw_source: str, pixiv_id: str = "", self_host: str = "") -> dict[str, str]:
    """Canonicalize a booru ``source`` value into url / platform / pid / author_id.

    Shared by the Danbooru JSON, Gelbooru HTML, and Moebooru JSON extractors so every
    booru flavour resolves X/Twitter and Pixiv origins identically. ``self_host`` names the
    booru the post came from, so links back to that same booru are dropped while links to a
    *different* booru survive for the one-hop follow-up.
    """
    raw_source = (raw_source or "").strip()
    pixiv_id = (pixiv_id or "").strip()
    out = {"url": "", "platform": "", "pid": "", "author_id": ""}

    m_xweb = _X_WEB_STATUS_RE.search(raw_source)
    m_xstat = _X_STATUS_RE.search(raw_source)
    if m_xweb:
        tid = m_xweb.group(1)
        out.update(url=f"https://x.com/i/status/{tid}", platform="X/Twitter", pid=tid)
        return out
    if m_xstat:
        handle, tid = m_xstat.group(1), m_xstat.group(2)
        out.update(url=f"https://x.com/{handle}/status/{tid}", platform="X/Twitter", pid=tid)
        if handle.lower() != "i":
            out["author_id"] = handle
        return out
    if pixiv_id.isdigit():
        out.update(url=f"https://www.pixiv.net/artworks/{pixiv_id}", platform="Pixiv", pid=pixiv_id)
        return out

    if not raw_source.lower().startswith(("http://", "https://")):
        return out
    if _is_booru_self_link(raw_source, self_host):
        return out

    for regex in (_PIXIV_ARTWORK_URL_RE, _PIXIV_LEGACY_URL_RE, _PIXIV_CDN_URL_RE):
        pm = regex.search(raw_source)
        if pm:
            pid = pm.group(1)
            out.update(url=f"https://www.pixiv.net/artworks/{pid}", platform="Pixiv", pid=pid)
            return out

    xm_prof = _X_PROFILE_RE.search(raw_source)
    if xm_prof and xm_prof.group(1).lower() not in _RESERVED_X_HANDLES:
        handle = xm_prof.group(1)
        out.update(url=f"https://x.com/{handle}", platform="X/Twitter", author_id=handle)
        return out

    low = raw_source.lower()
    platform = ""
    if "yande.re" in low:
        platform = "Yande.re"
    elif "konachan" in low:
        platform = "Konachan"
    elif "gelbooru" in low:
        platform = "Gelbooru"
    elif "bilibili.com" in low:
        platform = "Bilibili"
    elif "artstation.com" in low:
        platform = "ArtStation"
    out.update(url=raw_source, platform=platform)
    return out


def extract_danbooru_origin(post: dict[str, Any], fallback_host: str = "danbooru.donmai.us") -> dict[str, str]:
    """Extract canonical Pixiv / X original source, PID, author handle, and tags from a Danbooru post dict."""
    post_id = str(post.get("id") or "").strip()
    pixiv_id = str(post.get("pixiv_id") or "").strip()
    raw_source = str(post.get("source") or "").strip()
    artist = str(post.get("tag_string_artist") or "").strip().replace(" ", ", ")
    character = str(post.get("tag_string_character") or "").strip().replace(" ", ", ")
    work = str(post.get("tag_string_copyright") or "").strip().replace(" ", ", ")
    post_url = f"https://{fallback_host}/posts/{post_id}" if post_id else ""

    origin = canonicalize_origin_source(raw_source, pixiv_id)

    return {
        "post_id": post_id,
        "post_url": post_url,
        "original_source_url": origin["url"],
        "original_platform": origin["platform"],
        "pid": origin["pid"],
        "author_id": origin["author_id"],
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

        origin = await _apply_pixiv_ajax_fallback(client, origin)
        return origin
    finally:
        if owns_client and client is not None:
            await client.aclose()


async def _apply_pixiv_ajax_fallback(client: httpx.AsyncClient, origin: dict[str, str]) -> dict[str, str]:
    """Fill in the Pixiv author id / artist name when only the artwork PID is known."""
    if origin.get("original_platform") == "Pixiv" and str(origin.get("pid") or "").isdigit() and (
        not origin.get("author_id") or not origin.get("artist")
    ):
        try:
            pix = await fetch_pixiv_ajax_meta(client, str(origin["pid"]))
            if pix.get("author_id"):
                origin["author_id"] = pix["author_id"]
            if not origin.get("artist") and pix.get("artist"):
                origin["artist"] = pix["artist"]
            if pix.get("title"):
                origin["title"] = pix["title"]
        except Exception:
            pass
    return origin


def _decode_tag_query_value(raw: str) -> str:
    """Decode a ``tags=`` query value (plus-encoded, percent-encoded)."""
    from urllib.parse import unquote_plus

    try:
        return unquote_plus(raw or "").strip()
    except Exception:
        return (raw or "").replace("+", " ").strip()


def html_unescape(raw: str) -> str:
    """Decode the handful of HTML entities Gelbooru emits in its Source/tag markup."""
    if not raw or "&" not in raw:
        return raw or ""
    out = raw
    for entity, char in _HTML_BASIC_ENTITIES:
        out = out.replace(entity, char)

    def _numeric(match: re.Match[str]) -> str:
        body = match.group(1)
        try:
            code = int(body[1:], 16) if body[:1] in ("x", "X") else int(body)
        except ValueError:
            return match.group(0)
        if 0x20 <= code <= 0x10FFFF:
            return chr(code)
        return match.group(0)

    return _HTML_ENTITY_RE.sub(_numeric, out)


def _strip_trailing_url_punctuation(url: str) -> str:
    return (url or "").rstrip(".,;)]}\"'。，）、")


def _html_to_plain_text(raw_html: str) -> str:
    with_breaks = _HTML_BREAK_TAG_RE.sub("\n", raw_html or "")
    return html_unescape(_HTML_TAG_RE.sub(" ", with_breaks)).replace("\u00a0", " ")


def _extract_gelbooru_source_url(inner_html: str) -> str:
    """Pull the ``Source:`` URL out of a Gelbooru list item (anchor href first, then plain text)."""
    for match in _HTML_HREF_RE.finditer(inner_html or ""):
        href = html_unescape(match.group(1)).strip()
        if href.lower().startswith(("http://", "https://")):
            return _strip_trailing_url_punctuation(href)
    for match in _HTML_PLAIN_URL_RE.finditer(_html_to_plain_text(inner_html or "")):
        candidate = _strip_trailing_url_punctuation(html_unescape(match.group(0)).strip())
        if candidate:
            return candidate
    return ""


def _gelbooru_tag_names(inner_html: str, attrs: str = "") -> list[str]:
    names: list[str] = []
    for match in _HTML_HREF_RE.finditer(inner_html or ""):
        href = html_unescape(match.group(1))
        tag_match = _HTML_TAGS_QUERY_RE.search(href)
        if tag_match:
            decoded = _decode_tag_query_value(tag_match.group(1))
            if decoded:
                names.append(decoded)
    if not names:
        attr_match = _HTML_TAGS_QUERY_RE.search(attrs or "")
        if attr_match:
            decoded = _decode_tag_query_value(attr_match.group(1))
            if decoded:
                names.append(decoded)
    return names


def _merge_tag_names(existing: str, incoming: list[str]) -> str:
    merged: list[str] = []
    for chunk in (existing or "").split(","):
        chunk = chunk.strip()
        if chunk and chunk not in merged:
            merged.append(chunk)
    for name in incoming or []:
        name = (name or "").strip()
        if name and name not in merged:
            merged.append(name)
    return ", ".join(merged)


def parse_gelbooru_post_html(html_text: str, post_id: str = "") -> dict[str, str] | None:
    """Parse a Gelbooru post page (``index.php?page=post&s=view&id=<id>``).

    Gelbooru's public DAPI JSON endpoint answers HTTP 401 without an API key while the post
    HTML page is open, so ``Source:`` plus the artist/copyright/character tag links are
    scraped from the DOM instead.
    """
    html = (html_text or "").strip()
    if not html:
        return None

    raw_source = ""
    artist = ""
    work = ""
    character = ""

    for match in _HTML_LI_BLOCK_RE.finditer(html):
        attrs, inner = match.group(1), match.group(2)
        lower_attrs = attrs.lower()
        if not raw_source and "tag-type-source" in lower_attrs:
            raw_source = _extract_gelbooru_source_url(inner)
        elif "tag-type-artist" in lower_attrs:
            artist = _merge_tag_names(artist, _gelbooru_tag_names(inner, attrs))
        elif "tag-type-copyright" in lower_attrs:
            work = _merge_tag_names(work, _gelbooru_tag_names(inner, attrs))
        elif "tag-type-character" in lower_attrs:
            character = _merge_tag_names(character, _gelbooru_tag_names(inner, attrs))

    if not raw_source:
        raw_source = _extract_gelbooru_source_url(html)

    origin = canonicalize_origin_source(raw_source, self_host="gelbooru.com")
    clean_post_id = (post_id or "").strip()
    post_url = (
        f"https://gelbooru.com/index.php?page=post&s=view&id={clean_post_id}"
        if clean_post_id.isdigit()
        else ""
    )
    if not origin["url"] and not artist and not work and not character and not origin["platform"]:
        return None
    return {
        "post_id": clean_post_id,
        "post_url": post_url,
        "original_source_url": origin["url"],
        "original_platform": origin["platform"],
        "pid": origin["pid"],
        "author_id": origin["author_id"],
        "artist": artist,
        "work": work,
        "character": character,
    }


def _extract_namespaced_tags(raw_tags: str, namespace: str) -> str:
    prefix = f"{namespace}:"
    names = [
        token[len(prefix):].strip()
        for token in (raw_tags or "").split()
        if token.lower().startswith(prefix)
    ]
    return ", ".join([name for name in names if name])


def extract_moebooru_origin(post: dict[str, Any], host: str) -> dict[str, str]:
    """Extract provenance from a Moebooru (Yande.re / Konachan) post dict."""
    clean_host = (host or "").strip().lower().removeprefix("https://").removeprefix("http://").rstrip("/")
    post_id = str(post.get("id") or "").strip()
    raw_source = str(post.get("source") or "").strip()
    raw_tags = str(post.get("tags") or "")
    origin = canonicalize_origin_source(raw_source, self_host=clean_host)
    return {
        "post_id": post_id,
        "post_url": f"https://{clean_host}/post/show/{post_id}" if post_id and clean_host else "",
        "original_source_url": origin["url"],
        "original_platform": origin["platform"],
        "pid": origin["pid"],
        "author_id": origin["author_id"],
        "artist": _extract_namespaced_tags(raw_tags, "artist"),
        "work": _extract_namespaced_tags(raw_tags, "copyright"),
        "character": _extract_namespaced_tags(raw_tags, "character"),
    }


async def _follow_origin_one_hop(
    client: httpx.AsyncClient,
    origin: dict[str, str],
) -> dict[str, str]:
    """Follow a booru ``source`` that itself points at a Danbooru post, then resolve Pixiv authors."""
    hop = _DANBOORU_POST_URL_RE.search(origin.get("original_source_url") or "")
    if hop:
        host = f"{hop.group(1).lower()}.donmai.us"
        hop_url = f"https://{host}/posts/{hop.group(2)}.json"
        try:
            resp = await client.get(hop_url)
            if resp.status_code == 200:
                post = resp.json()
                if isinstance(post, dict) and post.get("id"):
                    hop_origin = extract_danbooru_origin(post, fallback_host=host)
                    for key in ("original_source_url", "original_platform", "pid", "author_id"):
                        if hop_origin.get(key):
                            origin[key] = hop_origin[key]
                    for key in ("artist", "work", "character"):
                        if not origin.get(key) and hop_origin.get(key):
                            origin[key] = hop_origin[key]
        except Exception:
            pass
    return await _apply_pixiv_ajax_fallback(client, origin)


async def enrich_booru_post_url(
    url: str,
    proxy_url: str = "",
    client: httpx.AsyncClient | None = None,
) -> dict[str, str] | None:
    """Resolve any supported booru post URL into its original X/Pixiv source and author metadata.

    Supports Danbooru / Safebooru (JSON), Gelbooru (HTML page), and Yande.re / Konachan
    (``post.json?tags=id:<id>``). A booru ``source`` that points at a Danbooru post is
    followed one hop further so the X/Twitter or Pixiv original still surfaces.
    """
    target = (url or "").strip()
    if not target:
        return None

    is_danbooru = _DANBOORU_POST_URL_RE.search(target) is not None
    gelbooru_match = _GELBOORU_POST_URL_RE.search(target) or _GELBOORU_ANY_POST_URL_RE.search(target)
    yandere_match = _YANDERE_POST_URL_RE.search(target)
    konachan_match = _KONACHAN_POST_URL_RE.search(target)
    if not (is_danbooru or gelbooru_match or yandere_match or konachan_match):
        return None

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
        if is_danbooru:
            origin = await enrich_danbooru_post_url(target, client=client)
            if origin is None:
                return None
            return await _apply_pixiv_ajax_fallback(client, origin)

        origin: dict[str, str] | None = None
        if gelbooru_match:
            post_id = gelbooru_match.group(1)
            post_url = f"https://gelbooru.com/index.php?page=post&s=view&id={post_id}"
            try:
                resp = await client.get(
                    post_url,
                    headers={"Accept": "text/html,application/xhtml+xml"},
                )
                if resp.status_code == 200:
                    origin = parse_gelbooru_post_html(resp.text, post_id)
                    if origin is not None and not origin.get("post_url"):
                        origin["post_url"] = post_url
            except Exception:
                origin = None
        elif yandere_match:
            post_id = yandere_match.group(1)
            origin = await _fetch_moebooru_origin(client, "yande.re", post_id)
        elif konachan_match:
            post_id = konachan_match.group(1)
            origin = await _fetch_moebooru_origin(client, "konachan.com", post_id)

        if origin is None:
            return None
        return await _follow_origin_one_hop(client, origin)
    finally:
        if owns_client and client is not None:
            await client.aclose()


async def _fetch_moebooru_origin(
    client: httpx.AsyncClient,
    host: str,
    post_id: str,
) -> dict[str, str] | None:
    """Fetch a Moebooru post list (``post.json?tags=id:<id>``) and extract its origin."""
    try:
        resp = await client.get(f"https://{host}/post.json", params={"tags": f"id:{post_id}"})
        if resp.status_code != 200:
            return None
        posts = resp.json()
        if not isinstance(posts, list) or not posts:
            return None
        post = posts[0]
        if not isinstance(post, dict):
            return None
        return extract_moebooru_origin(post, host)
    except Exception:
        return None


async def enrich_filename_clue(clue: FilenameClue, proxy_url: str = "") -> FilenameClue:
    """
    Optionally enrich Pixiv PID, Danbooru/Safebooru/Gelbooru/Yande.re/Konachan post, or MD5
    filename clues with original X/Pixiv source links, artist/character/work metadata, and
    author user IDs.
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

            if clue.platform in ("Danbooru", "Safebooru", "Gelbooru", "Yande.re", "Konachan") and clue.pid:
                if clue.platform == "Safebooru":
                    target_url = f"https://safebooru.donmai.us/posts/{clue.pid}"
                elif clue.platform == "Danbooru":
                    target_url = f"https://danbooru.donmai.us/posts/{clue.pid}"
                elif clue.platform == "Gelbooru":
                    target_url = f"https://gelbooru.com/index.php?page=post&s=view&id={clue.pid}"
                elif clue.platform == "Yande.re":
                    target_url = f"https://yande.re/post/show/{clue.pid}"
                else:
                    target_url = f"https://konachan.com/post/show/{clue.pid}"
                origin = await enrich_booru_post_url(target_url, client=client)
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
