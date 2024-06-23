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

