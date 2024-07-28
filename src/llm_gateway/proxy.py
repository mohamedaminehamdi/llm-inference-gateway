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

        headers = {"x-gateway-backend": backend}
        if stream and resp.status_code == 200:
            return StreamingResponse(
                _relay(resp, model, backend, start),
                media_type=resp.headers.get("content-type", "text/event-stream"),
                headers={**headers, "cache-control": "no-cache"},
            )
        if resp.status_code == 200:
            metrics.record_usage(model, backend, _json_field(resp.content, "usage"))
        _observe(model, backend, resp.status_code, start)
        return Response(
            resp.content,
            status_code=resp.status_code,
            media_type=resp.headers.get("content-type"),
            headers=headers,
        )

    _observe(model, targets[-1], 502, start)
    return openai_error(502, f"No backend available for model '{model}'.", "server_error")


async def _relay(
    resp: httpx.Response, model: str, backend: str, start: float
) -> AsyncIterator[bytes]:
    """Yield upstream bytes unchanged while watching SSE events for the first token and usage."""
    seen_token = False
    pending = b""
    try:
        async for chunk in resp.aiter_bytes():
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                event = _parse_event(line, want_tokens=not seen_token)
                if event is None:
                    continue
                if not seen_token and _has_token(event):
                    seen_token = True
                    metrics.TTFT.labels(model, backend).observe(time.perf_counter() - start)
                # Only present when the client sent stream_options.include_usage.
                metrics.record_usage(model, backend, event.get("usage"))
            yield chunk
    except httpx.TransportError as exc:
        # Headers are already sent, so the client just sees the stream end early.
        _upstream_error(backend, "stream", exc)
    finally:
        # Shielded so a client disconnect still closes the upstream (which aborts generation).
        with anyio.CancelScope(shield=True):
            await resp.aclose()
        _observe(model, backend, 200, start)


def _parse_event(line: bytes, want_tokens: bool) -> dict[str, Any] | None:
    if not line.startswith(b"data:"):
        return None
    data = line[5:].strip()
    # Once the first token is seen only usage matters, so skip decoding every other chunk.
    if data == b"[DONE]" or (not want_tokens and b'"usage"' not in data):
        return None
    try:
        event = json.loads(data)
    except ValueError:
        return None
    return event if isinstance(event, dict) else None


def _has_token(event: dict[str, Any]) -> bool:
    for choice in event.get("choices") or []:
        delta = choice.get("delta") or {}
        if delta.get("content") or delta.get("tool_calls"):
            return True
    return False


def _json_field(content: bytes, field: str) -> Any:
    try:
        return json.loads(content).get(field)
    except (ValueError, AttributeError):
        return None


def _observe(model: str, backend: str, status: int, start: float) -> None:
    metrics.REQUESTS.labels(model, backend, str(status)).inc()
    metrics.LATENCY.labels(model, backend).observe(time.perf_counter() - start)


def _upstream_error(backend: str, reason: str, exc: Exception | None = None) -> None:
    metrics.UPSTREAM_ERRORS.labels(backend, reason).inc()
    log.warning("upstream %s failed: %s %r", backend, reason, exc)
