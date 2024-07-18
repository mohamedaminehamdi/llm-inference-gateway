"""FastAPI application: OpenAI-compatible routes, auth, rate limiting, health and metrics.

Run with: uvicorn llm_gateway.app:create_app --factory
"""

from __future__ import annotations

import asyncio
import hmac
import math
import os
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import __version__, metrics
from .config import APIKey, Config, load_config
from .proxy import forward_chat, openai_error
from .ratelimit import TokenBucket

_ERROR_TYPES = {401: "authentication_error", 404: "not_found_error", 429: "rate_limit_error"}


def create_app(config: Config | None = None) -> FastAPI:
    config = config or load_config(os.environ.get("GATEWAY_CONFIG", "config.yaml"))
    buckets = {
        key.name: TokenBucket(rate=limit.requests_per_minute / 60, capacity=limit.burst)
        for key in config.api_keys
        if (limit := key.rate_limit or config.rate_limit)
    }

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # One pooled client per backend, so timeouts and limits are per backend.
        async with AsyncExitStack() as stack:
            app.state.clients = {
                name: await stack.enter_async_context(
                    httpx.AsyncClient(
                        base_url=backend.url,
                        timeout=httpx.Timeout(backend.timeout, connect=backend.connect_timeout),
                        limits=httpx.Limits(max_connections=backend.max_connections),
                        headers={"Authorization": f"Bearer {backend.api_key}"}
                        if backend.api_key
                        else None,
                    )
                )
                for name, backend in config.backends.items()
            }
            yield

    app = FastAPI(title="LLM Inference Gateway", version=__version__, lifespan=lifespan)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        error_type = _ERROR_TYPES.get(exc.status_code, "invalid_request_error")
        return openai_error(exc.status_code, str(exc.detail), error_type, exc.headers)

    # async on purpose: FastAPI runs sync dependencies in a thread pool, and the buckets
    # rely on the event loop for atomic updates.
    async def authorize(request: Request) -> APIKey:
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        key = next(
            (
                k
                for k in config.api_keys
                if scheme.lower() == "bearer"
                and hmac.compare_digest(k.key.encode(), token.encode())
            ),
            None,
        )
        if key is None:
            raise HTTPException(401, "Invalid or missing API key.")
        bucket = buckets.get(key.name)
        if bucket is not None and (wait := bucket.acquire()):
            metrics.RATE_LIMITED.labels(key.name).inc()
            raise HTTPException(429, "Rate limit exceeded.", {"Retry-After": str(math.ceil(wait))})
        return key

    @app.get("/v1/models", dependencies=[Depends(authorize)])
    async def list_models() -> dict:
        return {
            "object": "list",
            "data": [
                {"id": name, "object": "model", "created": 0, "owned_by": route.backend}
                for name, route in config.models.items()
            ],
        }

    @app.post("/v1/chat/completions", dependencies=[Depends(authorize)])
    async def chat_completions(request: Request) -> Response:
        try:
            body = await request.json()
        except ValueError:
            raise HTTPException(400, "Request body must be valid JSON.") from None
        if not isinstance(body, dict) or not isinstance(body.get("model"), str):
            raise HTTPException(400, "'model' is required.")
        route = config.models.get(body["model"])
        if route is None:
            raise HTTPException(404, f"The model '{body['model']}' does not exist.")
        return await forward_chat(request.app.state.clients, body["model"], route, body)

    @app.get("/healthz")
    async def healthz() -> dict:
        return {"status": "ok"}

    @app.get("/readyz")
    async def readyz(request: Request) -> JSONResponse:
        """Ready when at least one backend answers; per-backend state is in the body."""
        clients = request.app.state.clients
        results = await asyncio.gather(*(_probe(client) for client in clients.values()))
        backends = dict(zip(clients, results, strict=True))
        ready = any(results)
        return JSONResponse(
            {"ready": ready, "backends": backends}, status_code=200 if ready else 503
        )

    @app.get("/metrics")
    async def prometheus_metrics() -> Response:
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)

    return app


async def _probe(client: httpx.AsyncClient) -> bool:
    try:
        return (await client.get("models", timeout=2.0)).is_success
    except httpx.HTTPError:
        return False
