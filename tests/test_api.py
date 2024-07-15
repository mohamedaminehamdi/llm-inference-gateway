import json

import httpx
import pytest

from .conftest import LIMITED_KEY, PRIMARY, SECONDARY

COMPLETION = {
    "id": "chatcmpl-1",
    "object": "chat.completion",
    "choices": [{"index": 0, "message": {"role": "assistant", "content": "Hi!"}}],
    "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
}
CHAT = {"model": "llama", "messages": [{"role": "user", "content": "Hello"}]}


def test_healthz(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_models_lists_configured_models(client):
    resp = client.get("/v1/models")
    assert resp.status_code == 200
    assert [m["id"] for m in resp.json()["data"]] == ["llama", "solo"]

