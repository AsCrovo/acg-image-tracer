"""Two-stage AI provenance workflow backed by AIStudio2API."""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
from typing import Any

import httpx

from .booru_search import build_keyword_search_links, search_danbooru_by_tags, search_tracemoe
from .cache import TraceCache
from .config import TracerConfig
from .image_hash import compute_hashes, normalize_for_model

logger = logging.getLogger(__name__)

STAGE1_PROMPT = """你是一位资深的二次元插画/动漫/同人作品考据专家。请仔细观察用户提供的图片，提取用于溯源的关键线索，并严格以 JSON 格式输出（不要输出额外 Markdown 解释）。

JSON Schema 要求：
{
  "media_type": "illustration | manga | anime_screenshot | meme_edit | ai_generated | cosplay | unknown",
  "ai_probability_note": "简述是否疑似AI绘图及依据(如手部/线条/光影特征)",
  "characters": [
    {
      "name_zh": "角色中文名(未知填未知)",
      "name_ja": "角色日文原名(未知填空字符串)",
      "danbooru_tag": "Danbooru标准英文角色tag(如 hatsune_miku, rem_(re:zero)，不确定填空字符串)",
      "work_title": "所属作品/游戏/IP名称",
      "confidence": 0.0,
      "visual_evidence": "识别依据(发色/瞳色/发饰/服装细节)"
    }
  ],
  "ocr_clues": {
    "artist_signatures": ["画面角落的画师署名/@ID/Pixiv ID等"],
    "watermarks": ["平台水印/汉化组/转载水印"],
    "dialogue_text": "图中的台词/文字原文",
    "urls_or_ids": ["提取出的@handle或纯数字作品ID"]
  },
  "danbooru_tags": ["提取5到8个高区分度的Danbooru英文tag，优先角色tag与特殊服饰特征"],
  "suggested_queries": ["给出2到4个可直接放进Google/X/Pixiv搜原图的关键词组合"],
  "summary": "用1-2句中文总结图片内容及最可行的溯源方向"
}"""

STAGE2_PROMPT_TEMPLATE = """你是一位精通二次元插画、同人志、动画、VTuber与表情包考据的网络侦探。
用户在常规识图网站未能直接锁定原帖，请你结合以下阶段1已提取的线索，利用联网搜索能力尽可能找出这张图片的**原始发布者（画师/社团/UP主）、原帖链接（Pixiv/X/Twitter/Bilibili/萌娘百科等）、发布背景**。

阶段1线索参考：
{stage1_context}

请输出结构清晰、实事求是的中文考据报告：
1. **最可能的来源结论**（标注确定程度，切勿编造不存在的URL；没搜到直链就如实说明搜到了哪些关联信息）。
2. **角色与作品确认**。
3. **有效线索与可点击核验的检索路径**。"""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from model output, handling code fences and leading text."""
    text = raw_text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.DOTALL)
    if fence_match:
        text = fence_match.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]

    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    return {
        "media_type": "unknown",
        "ai_probability_note": "",
        "characters": [],
        "ocr_clues": {
            "artist_signatures": [],
            "watermarks": [],
            "dialogue_text": "",
            "urls_or_ids": [],
        },
        "danbooru_tags": [],
        "suggested_queries": [],
        "summary": raw_text[:500] if raw_text else "未能解析结构化结果",
    }


def _auth_headers(api_key: str) -> dict[str, str]:
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _extract_openai_text(resp_json: dict[str, Any]) -> str:
    choices = resp_json.get("choices") or []
    if not choices:
        return ""
    msg = choices[0].get("message") or {}
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(p.get("text", "")) for p in content if isinstance(p, dict)]
        return "\n".join(parts)
    return ""


def _extract_gemini_native_result(resp_json: dict[str, Any]) -> tuple[str, list[dict[str, str]]]:
    candidates = resp_json.get("candidates") or []
    if not candidates:
        return "", []
    first = candidates[0]
    parts = (first.get("content") or {}).get("parts") or []
    text = "\n".join(str(p.get("text", "")) for p in parts if isinstance(p, dict) and p.get("text"))
    grounding = first.get("groundingMetadata") or {}
    chunks = grounding.get("groundingChunks") or []
    sources: list[dict[str, str]] = []
    seen_urls: set[str] = set()
    for ch in chunks:
        web = ch.get("web") or {}
        url = str(web.get("uri") or "").strip()
        title = str(web.get("title") or url).strip()
        if url and url not in seen_urls:
            seen_urls.add(url)
            sources.append({"title": title, "url": url})
    return text, sources


def _extract_urls_from_markdown(text: str) -> list[dict[str, str]]:
    urls = re.findall(r"https?://[^\s\)\]>\"']+", text)
    seen: set[str] = set()
    out: list[dict[str, str]] = []
    for u in urls:
        clean = u.rstrip(".,;:")
        if clean not in seen:
            seen.add(clean)
            out.append({"title": clean, "url": clean})
    return out


class AiProvenanceService:
    """Orchestrates Stage 0 (cache), Stage 1 (Flash + Booru), and Stage 2 (Pro + Grounding)."""

    def __init__(self, config: TracerConfig, cache: TraceCache) -> None:
        self.config = config
        self.cache = cache

    async def check_upstream_health(self) -> dict[str, Any]:
        url = f"{self.config.aistudio_base_url}/models"
        try:
            async with httpx.AsyncClient(timeout=6.0) as client:
                resp = await client.get(url, headers=_auth_headers(self.config.aistudio_api_key))
            if resp.status_code == 200:
                models = [m.get("id") for m in (resp.json().get("data") or []) if m.get("id")]
                return {"aistudio_reachable": True, "models_count": len(models), "models_sample": models[:12]}
            return {"aistudio_reachable": False, "status_code": resp.status_code}
        except Exception as exc:
            return {"aistudio_reachable": False, "error": str(exc)}

    async def _call_flash_vision(self, img_b64: str, mime: str) -> dict[str, Any]:
        payload = {
            "model": self.config.flash_model,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": STAGE1_PROMPT},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img_b64}"}},
                    ],
                }
            ],
        }
        async with httpx.AsyncClient(timeout=45.0) as client:
            resp = await client.post(
                f"{self.config.aistudio_base_url}/chat/completions",
                headers=_auth_headers(self.config.aistudio_api_key),
                json=payload,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"AIStudio2API Stage1 error {resp.status_code}: {resp.text[:300]}")
        raw_text = _extract_openai_text(resp.json())
        return extract_json_object(raw_text)

    async def _call_pro_grounded(self, img_b64: str, mime: str, stage1_context: str) -> tuple[str, list[dict[str, str]], bool]:
        prompt = STAGE2_PROMPT_TEMPLATE.format(stage1_context=stage1_context)

        # Try native Gemini generateContent endpoint with Google Search Grounding first
        native_url = f"{self.config.aistudio_native_base_url}/models/{self.config.pro_model}:generateContent"
        native_headers = _auth_headers(self.config.aistudio_api_key)
        if self.config.aistudio_api_key:
            native_headers["x-goog-api-key"] = self.config.aistudio_api_key
        native_payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {"inlineData": {"mimeType": mime, "data": img_b64}},
                    ],
                }
            ],
            "tools": [{"googleSearch": {}}],
        }
        try:
            async with httpx.AsyncClient(timeout=90.0) as client:
                resp = await client.post(native_url, headers=native_headers, json=native_payload)
            if resp.status_code == 200:
                text, sources = _extract_gemini_native_result(resp.json())
                if text:
                    if not sources:
                        sources = _extract_urls_from_markdown(text)
                    return text, sources, True
        except Exception as exc:
            logger.debug("Native Gemini grounding failed, trying OpenAI compat: %s", exc)

        # Fallback to OpenAI-compatible chat/completions
        oai_payload: dict[str, Any] = {
            "model": self.config.pro_model,
            "temperature": 0.3,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{img_b64}"}},
                    ],
                }
            ],
        }
        async with httpx.AsyncClient(timeout=90.0) as client:
            resp = await client.post(
                f"{self.config.aistudio_base_url}/chat/completions",
                headers=_auth_headers(self.config.aistudio_api_key),
                json=oai_payload,
            )
        if resp.status_code >= 400:
            raise RuntimeError(f"AIStudio2API Stage2 error {resp.status_code}: {resp.text[:300]}")
        text = _extract_openai_text(resp.json())
        return text, _extract_urls_from_markdown(text), False

    async def run_fast_triage(
        self,
        image_bytes: bytes,
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Stage 0 + Stage 1: Perceptual cache check -> Flash vision -> Booru/Trace.moe lookup."""
        sha256, dhash = await asyncio.to_thread(compute_hashes, image_bytes)
        if not force_refresh:
            cached = self.cache.lookup(sha256, dhash, max_hamming=self.config.cache_max_hamming)
            if cached and cached.stage1 is not None:
                result = dict(cached.stage1)
                result["cached"] = True
                result["cache_match_type"] = cached.matched_by
                result["cache_hamming_distance"] = cached.hamming_dist
                result["sha256"] = sha256
                return result

        norm_bytes, mime = await asyncio.to_thread(normalize_for_model, image_bytes, 1024, 84)
        img_b64 = base64.b64encode(norm_bytes).decode("ascii")

        ai_data = await self._call_flash_vision(img_b64, mime)

        # Collect candidate Danbooru tags cleanly (character tag first, then visual tags)
        booru_query_tags: list[str] = []
        for ch in ai_data.get("characters") or []:
            if isinstance(ch, dict):
                tag = str(ch.get("danbooru_tag") or "").strip()
                if tag:
                    booru_query_tags.append(tag)
        for tag in ai_data.get("danbooru_tags") or []:
            tag_s = str(tag).strip()
            if tag_s and tag_s not in booru_query_tags:
                booru_query_tags.append(tag_s)

        media_type = str(ai_data.get("media_type") or "unknown")
        tasks = [search_danbooru_by_tags(booru_query_tags, proxy=self.config.outbound_proxy, limit=6)]
        if media_type == "anime_screenshot":
            tasks.append(search_tracemoe(norm_bytes, proxy=self.config.outbound_proxy, limit=4))

        gathered = await asyncio.gather(*tasks, return_exceptions=True)
        booru_matches = gathered[0] if not isinstance(gathered[0], Exception) else []
        anime_matches = gathered[1] if len(gathered) > 1 and not isinstance(gathered[1], Exception) else []

        ocr_clues = ai_data.get("ocr_clues") or {}
        ocr_ids = list(ocr_clues.get("urls_or_ids") or []) + list(ocr_clues.get("artist_signatures") or [])
        suggested_queries = list(ai_data.get("suggested_queries") or [])

        result: dict[str, Any] = {
            "sha256": sha256,
            "dhash_hex": f"{dhash & 0xFFFFFFFFFFFFFFFF:016x}",
            "cached": False,
            "model_used": self.config.flash_model,
            "media_type": media_type,
            "ai_probability_note": ai_data.get("ai_probability_note", ""),
            "summary": ai_data.get("summary", ""),
            "characters": ai_data.get("characters") or [],
            "ocr_clues": ocr_clues,
            "danbooru_tags": booru_query_tags[:10],
            "suggested_queries": suggested_queries,
            "verification_links": build_keyword_search_links(suggested_queries, ocr_ids),
            "booru_matches": booru_matches,
            "anime_matches": anime_matches,
        }
        self.cache.save_stage1(sha256, dhash, result)
        return result

    async def run_deep_search(
        self,
        image_bytes: bytes,
        stage1_summary: str = "",
        force_refresh: bool = False,
    ) -> dict[str, Any]:
        """Stage 2: Pro model + Google Search Grounding deep provenance investigation."""
        sha256, dhash = await asyncio.to_thread(compute_hashes, image_bytes)
        if not force_refresh:
            cached = self.cache.lookup(sha256, dhash, max_hamming=self.config.cache_max_hamming)
            if cached and cached.stage2 is not None:
                result = dict(cached.stage2)
                result["cached"] = True
                result["cache_match_type"] = cached.matched_by
                result["sha256"] = sha256
                return result

        if not stage1_summary:
            cached_s1 = self.cache.lookup(sha256, dhash, max_hamming=self.config.cache_max_hamming)
            if cached_s1 and cached_s1.stage1:
                stage1_summary = json.dumps(
                    {
                        "characters": cached_s1.stage1.get("characters"),
                        "ocr_clues": cached_s1.stage1.get("ocr_clues"),
                        "danbooru_tags": cached_s1.stage1.get("danbooru_tags"),
                        "suggested_queries": cached_s1.stage1.get("suggested_queries"),
                    },
                    ensure_ascii=False,
                )
            else:
                stage1_summary = "暂无阶段1线索，请直接根据图片特征与文字水印进行全网检索。"

        norm_bytes, mime = await asyncio.to_thread(normalize_for_model, image_bytes, 1024, 84)
        img_b64 = base64.b64encode(norm_bytes).decode("ascii")

        analysis_md, sources, grounded = await self._call_pro_grounded(img_b64, mime, stage1_summary)
        result: dict[str, Any] = {
            "sha256": sha256,
            "cached": False,
            "model_used": self.config.pro_model,
            "google_search_grounded": grounded,
            "analysis_markdown": analysis_md,
            "verified_sources": sources,
        }
        self.cache.save_stage2(sha256, dhash, result)
        return result
