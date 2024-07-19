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


def test_unknown_model_is_404(client):
    resp = client.post("/v1/chat/completions", json={**CHAT, "model": "gpt-4"})
    assert resp.status_code == 404
    assert "gpt-4" in resp.json()["error"]["message"]


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"messages": []}'])
def test_invalid_body_is_400(client, body):
    resp = client.post("/v1/chat/completions", content=body)
    assert resp.status_code == 400


def test_routes_to_backend_and_rewrites_model(client, upstream, metric):
    route = upstream.post(f"{PRIMARY}/chat/completions").respond(json=COMPLETION)
    before = metric("llm_gateway_prompt_tokens_total", model="llama", backend="primary")

    resp = client.post("/v1/chat/completions", json=CHAT)

    assert resp.status_code == 200
    assert resp.json() == COMPLETION
    assert resp.headers["x-gateway-backend"] == "primary"
    sent = json.loads(route.calls.last.request.content)
    assert sent["model"] == "llama3.2:1b"
    assert sent["messages"] == CHAT["messages"]
    # The client's gateway key must never leak upstream.
    assert "authorization" not in route.calls.last.request.headers
    assert metric("llm_gateway_prompt_tokens_total", model="llama", backend="primary") == before + 7


def test_routes_by_model(client, upstream):
    upstream.post(f"{SECONDARY}/chat/completions").respond(json=COMPLETION)
    resp = client.post("/v1/chat/completions", json={**CHAT, "model": "solo"})
    assert resp.headers["x-gateway-backend"] == "secondary"


def test_upstream_4xx_is_passed_through_without_failover(client, upstream):
    error = {"error": {"message": "bad request", "type": "invalid_request_error"}}
    upstream.post(f"{PRIMARY}/chat/completions").respond(400, json=error)
    fallback = upstream.post(f"{SECONDARY}/chat/completions")

    resp = client.post("/v1/chat/completions", json=CHAT)

    assert resp.status_code == 400
    assert resp.json() == error
    assert not fallback.called


def test_readyz(client, upstream):
    primary = upstream.get(f"{PRIMARY}/models").respond(json={"data": []})
    upstream.get(f"{SECONDARY}/models").mock(side_effect=httpx.ConnectError)

    resp = client.get("/readyz")
    assert resp.status_code == 200
    assert resp.json()["backends"] == {"primary": True, "secondary": False}

    primary.respond(503)
    assert client.get("/readyz").status_code == 503
