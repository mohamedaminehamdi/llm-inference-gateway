"""Forward chat completions upstream: failover, SSE passthrough and per-request metrics."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import AsyncIterator
from typing import Any

import anyio
import httpx
from fastapi.responses import JSONResponse, Response, StreamingResponse

from . import metrics
from .config import Route

log = logging.getLogger("llm_gateway")


def openai_error(
    status: int, message: str, type_: str, headers: dict[str, str] | None = None
) -> JSONResponse:
    """An error body in the shape OpenAI SDKs parse."""
    return JSONResponse(
        {"error": {"message": message, "type": type_, "code": None}},
        status_code=status,
        headers=headers,
    )


async def forward_chat(
    clients: dict[str, httpx.AsyncClient], model: str, route: Route, body: dict[str, Any]
) -> Response:
    payload = {**body, "model": route.upstream_model or model}
    stream = payload.get("stream") is True
    targets = [route.backend, *([route.fallback] if route.fallback else [])]
    start = time.perf_counter()

    for attempt, backend in enumerate(targets, start=1):
        client = clients[backend]
        try:
            request = client.build_request("POST", "chat/completions", json=payload)
            resp = await client.send(request, stream=stream)
            if stream and resp.status_code != 200:
                await resp.aread()  # error bodies are small; buffer them like any other response
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            # Nothing reached the upstream, so trying the next backend is safe.
            _upstream_error(backend, "connect", exc)
            continue
        except httpx.TransportError as exc:
            # The upstream may still be generating; retrying elsewhere would double the load.
            timed_out = isinstance(exc, httpx.TimeoutException)
            _upstream_error(backend, "timeout" if timed_out else "transport", exc)
            status = 504 if timed_out else 502
            _observe(model, backend, status, start)
            return openai_error(status, f"Upstream '{backend}' did not respond.", "server_error")

        if resp.status_code >= 500:
            _upstream_error(backend, f"http_{resp.status_code}")
            if attempt < len(targets):
                await resp.aclose()
                continue

