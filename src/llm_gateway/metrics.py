"""Prometheus metrics. Label values come from the config only, never from request input."""

from typing import Any

from prometheus_client import Counter, Histogram

REQUESTS = Counter(
    "llm_gateway_requests_total",
    "Routed chat completion requests by final status.",
    ["model", "backend", "status"],
)
LATENCY = Histogram(
    "llm_gateway_request_duration_seconds",
    "End-to-end request latency; for streams, until the last chunk.",
    ["model", "backend"],
    buckets=(0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120, 300),
)
TTFT = Histogram(
    "llm_gateway_time_to_first_token_seconds",
    "Time from request start to the first content chunk of a stream.",
    ["model", "backend"],
    buckets=(0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
PROMPT_TOKENS = Counter(
    "llm_gateway_prompt_tokens_total",
    "Prompt tokens reported by upstream usage.",
    ["model", "backend"],
)
COMPLETION_TOKENS = Counter(
    "llm_gateway_completion_tokens_total",
    "Completion tokens reported by upstream usage.",
    ["model", "backend"],
)
UPSTREAM_ERRORS = Counter(
    "llm_gateway_upstream_errors_total",
    "Failed upstream attempts (connect, timeout, transport, stream, http_5xx).",
    ["backend", "reason"],
)
RATE_LIMITED = Counter(
    "llm_gateway_rate_limited_total",
    "Requests rejected by the per-key rate limiter.",
    ["key"],
)


def record_usage(model: str, backend: str, usage: Any) -> None:
    """Add an OpenAI `usage` object to the token counters; ignores anything malformed."""
    if not isinstance(usage, dict):
        return
    for counter, field in (
        (PROMPT_TOKENS, "prompt_tokens"),
        (COMPLETION_TOKENS, "completion_tokens"),
    ):
        value = usage.get(field)
        if isinstance(value, int) and value > 0:
            counter.labels(model, backend).inc(value)
