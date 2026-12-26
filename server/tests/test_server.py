"""Unit & integration tests for ACG Image Tracer server."""

from __future__ import annotations

import io
import json
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw

from app.main import create_app
from tracer_core.ai_pipeline import AiProvenanceService, extract_json_object
from tracer_core.booru_search import reset_saucenao_key_cooldowns, search_saucenao_relay
from tracer_core.cache import TraceCache
from tracer_core.config import TracerConfig, parse_saucenao_keys
from tracer_core.image_hash import compute_hashes, hamming_distance


def _make_sample_png(width: int = 120, height: int = 90, color: tuple[int, int, int] = (20, 90, 200), format_name: str = "PNG") -> bytes:
    img = Image.new("RGB", (width, height), color)
    draw = ImageDraw.Draw(img)
    draw.rectangle([10, 10, width // 2, height // 2], fill=(250, 220, 40))
    draw.ellipse([width // 2, height // 3, width - 10, height - 10], fill=(240, 60, 100))
    buf = io.BytesIO()
    img.save(buf, format=format_name)
    return buf.getvalue()


def test_perceptual_dhash_similarity_and_cache():
    png_bytes = _make_sample_png(240, 180, format_name="PNG")
    # Re-encode as slightly compressed JPEG at different resolution
    with Image.open(io.BytesIO(png_bytes)) as im:
        resized = im.resize((160, 120))
        jpg_buf = io.BytesIO()
        resized.save(jpg_buf, format="JPEG", quality=75)
        jpg_bytes = jpg_buf.getvalue()

    sha_a, dhash_a = compute_hashes(png_bytes)
    sha_b, dhash_b = compute_hashes(jpg_bytes)

    assert sha_a != sha_b
    assert hamming_distance(dhash_a, dhash_b) <= 4

    cache = TraceCache(":memory:")
    cache.save_stage1(sha_a, dhash_a, {"summary": "miku sample", "characters": []})

    hit_exact = cache.lookup(sha_a, dhash_a)
    assert hit_exact is not None
    assert hit_exact.matched_by == "sha256"

    hit_similar = cache.lookup(sha_b, dhash_b, max_hamming=4)
    assert hit_similar is not None
    assert hit_similar.matched_by == "dhash"
    assert hit_similar.stage1["summary"] == "miku sample"
    cache.close()


def test_extract_json_object_handles_markdown_fences():
    raw = """Here is the analysis:
```json
{
  "media_type": "illustration",
  "characters": [{"name_zh": "初音未来", "danbooru_tag": "hatsune_miku", "confidence": 0.95}],
  "danbooru_tags": ["hatsune_miku", "twintails"]
}
```
Hope this helps!"""
    parsed = extract_json_object(raw)
    assert parsed["media_type"] == "illustration"
    assert parsed["characters"][0]["danbooru_tag"] == "hatsune_miku"


def test_fastapi_endpoints_auth_cache_and_traffic_header(tmp_path):
    db_file = str(tmp_path / "test_cache.db")
    cfg = TracerConfig(
        api_token="secret-token-123",
        aistudio_api_key="dummy-key",
        db_path=db_file,
        outbound_proxy="",
    )
    cache = TraceCache(db_file)
    svc = AiProvenanceService(cfg, cache)

    mock_flash_response = {
        "media_type": "illustration",
        "ai_probability_note": "手部线条自然",
        "characters": [
            {
                "name_zh": "初音未来",
                "name_ja": "初音ミク",
                "danbooru_tag": "hatsune_miku",
                "work_title": "Vocaloid",
                "confidence": 0.96,
                "visual_evidence": "青色双马尾与耳机",
            }
        ],
        "ocr_clues": {
            "artist_signatures": ["@demo_artist"],
            "watermarks": [],
            "dialogue_text": "",
            "urls_or_ids": ["@demo_artist"],
        },
        "danbooru_tags": ["hatsune_miku", "twintails", "headset"],
        "suggested_queries": ["hatsune_miku @demo_artist"],
        "summary": "疑似初音未来同人插画",
    }

    mock_booru_matches = [
        {
            "engine": "Danbooru",
            "post_url": "https://danbooru.donmai.us/posts/12345",
            "source_url": "https://www.pixiv.net/artworks/99887766",
            "preview_url": "https://cdn.example.com/thumb.jpg",
            "artist": "demo_artist",
            "character": "hatsune_miku",
            "copyright": "vocaloid",
            "similarity": None,
        }
    ]

    app = create_app(cfg, svc)
    png_bytes = _make_sample_png()

    with TestClient(app) as client:
        # 1. Unauthorized rejected
        resp_unauth = client.get("/api/v1/health")
        assert resp_unauth.status_code == 401

        # 2. Authorized health check
        with patch.object(svc, "check_upstream_health", new=AsyncMock(return_value={"aistudio_reachable": True})):
            resp_ok = client.get("/api/v1/health", headers={"Authorization": "Bearer secret-token-123"})
            assert resp_ok.status_code == 200
            assert resp_ok.json()["status"] == "ok"
            assert int(resp_ok.headers["X-Traffic-Bytes"]) > 0

        # 3. Stage 1 fast-triage + subsequent cache hit
        with (
            patch.object(svc, "_call_flash_vision", new=AsyncMock(return_value=mock_flash_response)) as flash_mock,
            patch("tracer_core.ai_pipeline.search_danbooru_by_tags", new=AsyncMock(return_value=mock_booru_matches)),
        ):
            r1 = client.post(
                "/api/v1/ai/fast-triage",
                headers={"Authorization": "Bearer secret-token-123"},
                files={"image": ("test.png", png_bytes, "image/png")},
            )
            assert r1.status_code == 200
            body1 = r1.json()
            assert body1["cached"] is False
            assert body1["characters"][0]["name_zh"] == "初音未来"
            assert body1["booru_matches"][0]["source_url"] == "https://www.pixiv.net/artworks/99887766"
            assert flash_mock.await_count == 1
            assert int(r1.headers["X-Traffic-Bytes"]) > len(png_bytes)

            # Second request with same image hits cache without calling Flash again
            r2 = client.post(
                "/api/v1/ai/fast-triage",
                headers={"Authorization": "Bearer secret-token-123"},
                files={"image": ("test.png", png_bytes, "image/png")},
            )
            assert r2.status_code == 200
            body2 = r2.json()
            assert body2["cached"] is True
            assert flash_mock.await_count == 1

        # 4. Stage 2 deep-search
        with patch.object(
            svc,
            "_call_pro_grounded",
            new=AsyncMock(
                return_value=(
                    "已通过联网搜索确认画师原帖。",
                    [{"title": "Pixiv Artwork", "url": "https://www.pixiv.net/artworks/99887766"}],
                    True,
                )
            ),
        ):
            r3 = client.post(
                "/api/v1/ai/deep-search",
                headers={"Authorization": "Bearer secret-token-123"},
                files={"image": ("test.png", png_bytes, "image/png")},
            )
            assert r3.status_code == 200
            body3 = r3.json()
            assert body3["google_search_grounded"] is True
            assert body3["verified_sources"][0]["url"] == "https://www.pixiv.net/artworks/99887766"


def test_saucenao_relay_multi_key_rotation_and_quota_error():
    import asyncio
    from types import SimpleNamespace

    assert parse_saucenao_keys("k1, k2\nk1") == ["k1", "k2"]
    reset_saucenao_key_cooldowns()
    seen_keys: list[str] = []

    async def fake_request_rotate(method, url, proxy=None, timeout=18.0, params=None, files=None):
        key = (params or {}).get("api_key", "")
        seen_keys.append(key)
        if key == "key_exhausted":
            payload = {"header": {"status": -2, "message": "Daily Search Limit Exceeded", "long_remaining": 0}}
            return SimpleNamespace(status_code=429, text=json.dumps(payload), json=lambda: payload)
        payload = {
            "header": {"status": 0, "long_remaining": 77},
            "results": [
                {
                    "header": {"similarity": "93.5", "index_name": "Pixiv", "thumbnail": "https://img/t.jpg"},
                    "data": {"title": "Artwork", "member_name": "Artist", "ext_urls": ["https://www.pixiv.net/artworks/12345"]},
                }
            ],
        }
        return SimpleNamespace(status_code=200, text=json.dumps(payload), json=lambda: payload)

    with patch("tracer_core.booru_search._request_with_fallback", side_effect=fake_request_rotate):
        res1 = asyncio.run(search_saucenao_relay(b"img", api_keys=["key_exhausted", "key_backup"]))
        res2 = asyncio.run(search_saucenao_relay(b"img", api_keys=["key_exhausted", "key_backup"]))

    assert res1["ok"] is True
    assert res1["long_remaining"] == 77
    assert res1["items"][0]["title"] == "Artwork"
    # Second call should skip cooled-down key_exhausted directly
    assert seen_keys == ["key_exhausted", "key_backup", "key_backup"]

    reset_saucenao_key_cooldowns()

    async def fake_request_all_dead(method, url, proxy=None, timeout=18.0, params=None, files=None):
        payload = {"header": {"status": -2, "message": "Daily Search Limit Exceeded", "long_remaining": 0}}
        return SimpleNamespace(status_code=200, text=json.dumps(payload), json=lambda: payload)

    with patch("tracer_core.booru_search._request_with_fallback", side_effect=fake_request_all_dead):
        res_dead = asyncio.run(search_saucenao_relay(b"img", api_keys=["k1", "k2"]))

    assert res_dead["ok"] is False
    assert res_dead.get("quota_exhausted") is True
    assert "用尽" in res_dead["error"]


def test_saucenao_relay_short_rate_limit_not_reported_as_daily():
    import asyncio
    from types import SimpleNamespace

    reset_saucenao_key_cooldowns()

    async def fake_short_limit(method, url, proxy=None, timeout=18.0, params=None, files=None):
        payload = {
            "header": {
                "status": -2,
                "message": "Search Rate Too High. Limit of 4 searches per 30 seconds reached.",
                "short_remaining": 0,
                "long_remaining": 45,
            }
        }
        return SimpleNamespace(status_code=429, text=json.dumps(payload), json=lambda: payload)

    with patch("tracer_core.booru_search._request_with_fallback", side_effect=fake_short_limit):
        res = asyncio.run(search_saucenao_relay(b"img", api_keys=["k_short"]))
        res_cooled = asyncio.run(search_saucenao_relay(b"img", api_keys=["k_short"]))

    assert res["ok"] is False
    assert res["quota_exhausted"] is False
    assert res.get("rate_limited") is True
    assert "30" in res["error"]
    assert res_cooled["ok"] is False
    assert res_cooled["quota_exhausted"] is False
    assert res_cooled.get("rate_limited") is True


def test_server_fail_closed_and_streaming_size_limit(tmp_path):
    import pytest

    with pytest.raises(RuntimeError):
        create_app(TracerConfig(listen_host="0.0.0.0", api_token="", db_path=str(tmp_path / "c.db")))

    cfg = TracerConfig(
        listen_host="127.0.0.1",
        api_token="tok-123",
        db_path=str(tmp_path / "c2.db"),
        max_image_bytes=1024,
    )
    app = create_app(cfg)
    with TestClient(app) as client:
        r = client.post(
            "/api/v1/ai/fast-triage",
            headers={"Authorization": "Bearer tok-123"},
            files={"image": ("big.png", b"x" * 4096, "image/png")},
        )
        assert r.status_code == 413


def test_server_cache_pruning_keeps_latest_entries():
    cache = TraceCache(":memory:", max_entries=100)
    for i in range(110):
        cache.save_stage1(f"sha_{i:04d}", i + 1, {"summary": f"item {i}"})
    stats = cache.stats()
    assert stats["total_entries"] == 100
    assert cache.lookup("sha_0109", 0) is not None
    cache.close()
