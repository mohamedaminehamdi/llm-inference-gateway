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

