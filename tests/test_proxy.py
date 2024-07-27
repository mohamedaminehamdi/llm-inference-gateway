"""Streaming passthrough, failover and the metrics they produce."""

import httpx

from .conftest import PRIMARY, SECONDARY

CHAT = {"model": "llama", "messages": [{"role": "user", "content": "Hello"}]}
SSE = (
    b'data: {"choices":[{"index":0,"delta":{"role":"assistant"}}]}\n\n'
    b'data: {"choices":[{"index":0,"delta":{"content":"Hel"}}]}\n\n'
    b'data: {"choices":[{"index":0,"delta":{"content":"lo"}}]}\n\n'
    b'data: {"choices":[],"usage":{"prompt_tokens":5,"completion_tokens":2,"total_tokens":7}}\n\n'
    b"data: [DONE]\n\n"
)
LABELS = {"model": "llama", "backend": "primary"}


def test_streaming_passthrough(client, upstream, metric):
    upstream.post(f"{PRIMARY}/chat/completions").respond(
        headers={"content-type": "text/event-stream"}, content=SSE
    )
    ttft_before = metric("llm_gateway_time_to_first_token_seconds_count", **LABELS)
    tokens_before = metric("llm_gateway_completion_tokens_total", **LABELS)

    with client.stream("POST", "/v1/chat/completions", json={**CHAT, "stream": True}) as resp:
        body = b"".join(resp.iter_bytes())

    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert body == SSE  # byte-for-byte passthrough
    assert metric("llm_gateway_time_to_first_token_seconds_count", **LABELS) == ttft_before + 1
    assert metric("llm_gateway_completion_tokens_total", **LABELS) == tokens_before + 2


def test_streaming_error_is_buffered(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").respond(400, json={"error": {"message": "no"}})
    resp = client.post("/v1/chat/completions", json={**CHAT, "stream": True})
    assert resp.status_code == 400
    assert resp.json() == {"error": {"message": "no"}}


def test_failover_on_connect_error(client, upstream, metric):
    upstream.post(f"{PRIMARY}/chat/completions").mock(side_effect=httpx.ConnectError)
    upstream.post(f"{SECONDARY}/chat/completions").respond(json={"choices": []})
    errors_before = metric("llm_gateway_upstream_errors_total", backend="primary", reason="connect")

    resp = client.post("/v1/chat/completions", json=CHAT)

    assert resp.status_code == 200
    assert resp.headers["x-gateway-backend"] == "secondary"
    assert (
        metric("llm_gateway_upstream_errors_total", backend="primary", reason="connect")
        == errors_before + 1
    )


def test_failover_on_5xx_for_streams(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").respond(503)
    upstream.post(f"{SECONDARY}/chat/completions").respond(
        headers={"content-type": "text/event-stream"}, content=SSE
    )
    resp = client.post("/v1/chat/completions", json={**CHAT, "stream": True})
    assert resp.headers["x-gateway-backend"] == "secondary"
    assert resp.content == SSE


def test_last_5xx_is_passed_through(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").respond(500)
    upstream.post(f"{SECONDARY}/chat/completions").respond(502, json={"error": "down"})
    resp = client.post("/v1/chat/completions", json=CHAT)
    assert resp.status_code == 502
    assert resp.json() == {"error": "down"}


def test_all_backends_unreachable_is_502(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").mock(side_effect=httpx.ConnectError)
    upstream.post(f"{SECONDARY}/chat/completions").mock(side_effect=httpx.ConnectTimeout)
    resp = client.post("/v1/chat/completions", json=CHAT)
    assert resp.status_code == 502
    assert resp.json()["error"]["type"] == "server_error"


def test_read_timeout_is_504_without_failover(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").mock(side_effect=httpx.ReadTimeout)
    fallback = upstream.post(f"{SECONDARY}/chat/completions")
    resp = client.post("/v1/chat/completions", json=CHAT)
    assert resp.status_code == 504
    assert not fallback.called


def test_metrics_endpoint(client, upstream):
    upstream.post(f"{PRIMARY}/chat/completions").respond(
        json={"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
    )
    client.post("/v1/chat/completions", json=CHAT)

    resp = client.get("/metrics")  # unauthenticated, like most scrape targets

    assert resp.status_code == 200
    text = resp.text
    assert 'llm_gateway_requests_total{backend="primary",model="llama",status="200"}' in text
    for name in (
        "llm_gateway_request_duration_seconds_bucket",
        "llm_gateway_time_to_first_token_seconds",
        "llm_gateway_prompt_tokens_total",
        "llm_gateway_completion_tokens_total",
        "llm_gateway_upstream_errors_total",
    ):
        assert name in text
