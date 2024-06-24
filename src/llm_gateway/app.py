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

