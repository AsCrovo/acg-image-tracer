"""FastAPI entrypoint for ACG Image Tracer server."""

from __future__ import annotations

import asyncio
import hmac
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse

from tracer_core.ai_pipeline import AiProvenanceService
from tracer_core.booru_search import search_iqdb_relay, search_saucenao_relay, search_tracemoe
from tracer_core.cache import TraceCache
from tracer_core.config import TracerConfig, load_config


class SimpleRateLimiter:
    """In-memory sliding window rate limiter to prevent accidental burst quota drain."""

    def __init__(self, max_requests: int = 30, window_seconds: int = 60) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str) -> None:
        now = time.monotonic()
        q = self._hits[key]
        while q and now - q[0] > self.window_seconds:
            q.popleft()
        if len(q) >= self.max_requests:
            raise HTTPException(status_code=429, detail="请求过于频繁，请稍后再试")
        q.append(now)


def create_app(config: TracerConfig | None = None, service: AiProvenanceService | None = None) -> FastAPI:
    cfg = config or load_config()
    if cfg.listen_host not in ("127.0.0.1", "localhost", "::1") and not cfg.api_token:
        raise RuntimeError(
            f"Refusing to bind non-loopback host {cfg.listen_host} without TRACER_API_TOKEN configured"
        )
    cache = TraceCache(cfg.db_path) if service is None else service.cache
    ai_service = service or AiProvenanceService(cfg, cache)
    limiter = SimpleRateLimiter(max_requests=40, window_seconds=60)

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        cache.close()

    app = FastAPI(
        title="ACG Image Tracer Server",
        version="1.0.0",
        lifespan=lifespan,
    )

    @app.middleware("http")
    async def traffic_accounting_middleware(request: Request, call_next):
        req_len = int(request.headers.get("content-length") or 0)
        response = await call_next(request)
        resp_body = b""
        if hasattr(response, "body_iterator"):
            chunks = [chunk async for chunk in response.body_iterator]
            resp_body = b"".join(chunks)
            headers = dict(response.headers)
            headers["X-Traffic-Bytes"] = str(req_len + len(resp_body))
            from fastapi.responses import Response

            return Response(
                content=resp_body,
                status_code=response.status_code,
                headers=headers,
                media_type=response.media_type,
            )
        resp_len = int(response.headers.get("content-length") or 0)
        response.headers["X-Traffic-Bytes"] = str(req_len + resp_len)
        return response

    def verify_auth(request: Request, authorization: str | None = Header(default=None)) -> None:
        client_ip = request.client.host if request.client else "unknown"
        limiter.check(client_ip)
        if not cfg.api_token:
            return
        expected = f"Bearer {cfg.api_token}"
        if not hmac.compare_digest(authorization or "", expected):
            raise HTTPException(status_code=401, detail="Unauthorized: invalid bearer token")

    async def _read_image(image: UploadFile) -> bytes:
        chunks: list[bytes] = []
        total = 0
        chunk_size = 64 * 1024
        while True:
            chunk = await image.read(chunk_size)
            if not chunk:
                break
            total += len(chunk)
            if total > cfg.max_image_bytes:
                raise HTTPException(status_code=413, detail="图片体积超过限制")
            chunks.append(chunk)
        if total == 0:
            raise HTTPException(status_code=400, detail="上传图片不能为空")
        return b"".join(chunks)

    @app.get("/api/v1/health")
    async def health(_auth: None = Depends(verify_auth)):
        upstream = await ai_service.check_upstream_health()
        return {
            "status": "ok",
            "listen": f"{cfg.listen_host}:{cfg.listen_port}",
            "flash_model": cfg.flash_model,
            "pro_model": cfg.pro_model,
            "cache_stats": cache.stats(),
            "upstream": upstream,
        }

    @app.post("/api/v1/ai/fast-triage")
    async def fast_triage(
        image: UploadFile = File(...),
        force_refresh: bool = Form(default=False),
        _auth: None = Depends(verify_auth),
    ):
        data = await _read_image(image)
        try:
            res = await ai_service.run_fast_triage(data, force_refresh=force_refresh)
            return JSONResponse(content=res)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"AI 快筛失败: {exc}") from exc

    @app.post("/api/v1/ai/deep-search")
    async def deep_search(
        image: UploadFile = File(...),
        stage1_summary: str = Form(default=""),
        force_refresh: bool = Form(default=False),
        _auth: None = Depends(verify_auth),
    ):
        data = await _read_image(image)
        try:
            res = await ai_service.run_deep_search(
                data, stage1_summary=stage1_summary, force_refresh=force_refresh
            )
            return JSONResponse(content=res)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Pro 联网深搜失败: {exc}") from exc

    @app.post("/api/v1/proxy-search")
    async def proxy_search(
        image: UploadFile = File(...),
        engines: str = Form(default="saucenao,tracemoe,iqdb"),
        _auth: None = Depends(verify_auth),
    ):
        """Emergency server-relay reverse image search when mobile has no VPN."""
        data = await _read_image(image)
        requested = {e.strip().lower() for e in engines.split(",") if e.strip()}
        tasks = []
        labels = []
        if "saucenao" in requested:
            labels.append("saucenao")
            tasks.append(
                search_saucenao_relay(
                    data,
                    proxy=cfg.outbound_proxy,
                    api_key=cfg.saucenao_api_key,
                    api_keys=cfg.resolved_saucenao_api_keys(),
                )
            )
        if "tracemoe" in requested:
            labels.append("tracemoe")
            tasks.append(search_tracemoe(data, proxy=cfg.outbound_proxy))
        if "iqdb" in requested:
            labels.append("iqdb")
            tasks.append(search_iqdb_relay(data, proxy=cfg.outbound_proxy))

        if not tasks:
            return {"results": []}

        raw = await asyncio.gather(*tasks, return_exceptions=True)
        formatted = []
        for idx, out in enumerate(raw):
            eng = labels[idx]
            if isinstance(out, Exception):
                formatted.append({"engine": eng, "ok": False, "error": str(out), "items": []})
            elif eng == "tracemoe":
                formatted.append({"engine": "Trace.moe", "ok": True, "items": out})
            else:
                formatted.append(out)
        return {"results": formatted}

    return app


app = create_app()
