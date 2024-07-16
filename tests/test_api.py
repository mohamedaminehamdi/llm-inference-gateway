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


@pytest.mark.parametrize("header", [None, "Bearer wrong-key-0123456789", "Basic dGVzdA=="])
def test_rejects_bad_api_key(client, header):
    headers = {"Authorization": header} if header else {}
    client.headers.pop("Authorization")
    resp = client.post("/v1/chat/completions", json=CHAT, headers=headers)
    assert resp.status_code == 401
    assert resp.json()["error"]["type"] == "authentication_error"


def test_rate_limit_per_key(client, metric):
    before = metric("llm_gateway_rate_limited_total", key="limited")
    headers = {"Authorization": f"Bearer {LIMITED_KEY}"}
    statuses = [client.get("/v1/models", headers=headers).status_code for _ in range(3)]
    assert statuses == [200, 200, 429]  # burst of 2, then empty

    resp = client.get("/v1/models", headers=headers)
    assert resp.json()["error"]["type"] == "rate_limit_error"
    assert 0 < int(resp.headers["Retry-After"]) <= 60
    assert metric("llm_gateway_rate_limited_total", key="limited") == before + 2
    # Other keys have their own (here unlimited) bucket.
    assert client.get("/v1/models").status_code == 200

