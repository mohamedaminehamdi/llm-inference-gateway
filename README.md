# llm-inference-gateway

[![ci](https://github.com/mohamedaminehamdi/llm-inference-gateway/actions/workflows/ci.yml/badge.svg)](https://github.com/mohamedaminehamdi/llm-inference-gateway/actions/workflows/ci.yml)

A small, OpenAI-compatible gateway for self-hosted model servers such as
[vLLM](https://docs.vllm.ai) and [Ollama](https://ollama.com). Clients keep using the
OpenAI SDK; the gateway adds the parts a bare inference server lacks:

- **Routing** by `model` to the backend declared in YAML, with optional model-name rewriting.
- **Failover** to a fallback backend on connect errors and 5xx responses.
- **API keys** and **per-key token-bucket rate limiting**.
- **Streaming** (`stream: true`) relayed byte-for-byte as server-sent events.
- **Prometheus metrics**: requests, latency, time to first token, token usage, upstream errors.
- A **Docker Compose stack** (gateway, Ollama, Prometheus, Grafana) with a provisioned dashboard.

### Why

vLLM and Ollama both speak the OpenAI API, but each one serves its own models on its own port,
has little or no auth, and reports metrics from the server's point of view. Once several teams
share a few GPU boxes you want one endpoint, one set of keys, a CPU fallback for when the GPU node
is down, and latency/TTFT/token numbers measured where the client sees them. This gateway does
that in about 450 lines of Python and doesn't try to do more.

## Architecture

```mermaid
flowchart LR
    client["OpenAI SDK / curl"] -- "Bearer key" --> auth

    subgraph gateway["llm-inference-gateway (FastAPI)"]
        auth["auth + token bucket"] --> router["route by model"]
        router --> proxy["proxy: failover + SSE relay"]
        metrics[("/metrics")]
    end

    proxy -- primary --> vllm["vLLM (GPU)"]
    proxy -. "connect error / 5xx" .-> ollama["Ollama (CPU)"]
    prometheus["Prometheus"] -- scrape --> metrics
    grafana["Grafana"] --> prometheus
```

Request lifecycle for `POST /v1/chat/completions`:

1. Look up the `Authorization: Bearer <key>` (constant-time compare), then take a token from that
   key's bucket. Failures return `401` or `429` (with `Retry-After`).
2. Find the route for `body.model`. Unknown models return `404`.
3. Replace `model` with `upstream_model` and forward the body unchanged to the primary backend.
   The client's gateway key never goes upstream; the backend's own `api_key` is sent if set.
4. On a connect error or a 5xx, try the fallback. Any other response, including a 4xx, is
   returned as-is.
5. Streams are relayed chunk by chunk. While the bytes pass through, the gateway watches the SSE
   events for the first content token (TTFT) and a final `usage` object.

| Path | Module |
| --- | --- |
| `src/llm_gateway/app.py` | FastAPI app, auth and rate-limit dependency, health, metrics endpoint |
| `src/llm_gateway/proxy.py` | upstream forwarding, failover, SSE relay |
| `src/llm_gateway/config.py` | config schema (pydantic) and YAML loader with `${ENV}` interpolation |
| `src/llm_gateway/ratelimit.py` | token bucket |
| `src/llm_gateway/metrics.py` | Prometheus metric definitions |

## Quickstart

### Docker Compose (gateway + Ollama + Prometheus + Grafana)

```bash
docker compose up -d --build          # or: make up
```

On first start, the `ollama-pull` service downloads `llama3.2:1b` (about 1.3 GB). Then:

```bash
export KEY=sk-local-dev-change-me     # set GATEWAY_API_KEY before `up` to change it

curl -s localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model": "llama3.2", "messages": [{"role": "user", "content": "Say hi in five words."}]}'

# Streaming; include_usage makes token counters work for streams
curl -N localhost:8080/v1/chat/completions \
  -H "Authorization: Bearer $KEY" -H "Content-Type: application/json" \
  -d '{"model": "llama3.2", "stream": true, "stream_options": {"include_usage": true},
       "messages": [{"role": "user", "content": "Count to five."}]}'
```

Any OpenAI client works:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1", api_key="sk-local-dev-change-me")
for chunk in client.chat.completions.create(
    model="llama3.2", messages=[{"role": "user", "content": "Hi"}], stream=True
):
    print(chunk.choices[0].delta.content or "", end="")
```

| Service | URL |
| --- | --- |
| Gateway | http://localhost:8080 (OpenAPI docs at `/docs`) |
| Prometheus | http://localhost:9090 |
| Grafana | http://localhost:3000, with anonymous read access. The *LLM Inference Gateway* dashboard is the home page. Sign in with `admin`/`admin` to edit. |

### Local development

```bash
uv sync                                   # Python 3.12 + pinned deps from uv.lock
cp config.example.yaml config.yaml        # point it at your vLLM / Ollama
export WEB_APP_API_KEY=... BATCH_API_KEY=...
make run                                  # uvicorn with --reload on :8080
make check                                # ruff + pytest, same as CI
```

## Configuration reference

The gateway reads the YAML file named by `GATEWAY_CONFIG` (default `config.yaml`). Any string
value can use `${VAR}`, which fails at startup if `VAR` is unset, or `${VAR:-default}`.
Variables are expanded after YAML parsing, so a value can never change the document structure.
[`config.example.yaml`](config.example.yaml) shows every option.

**`backends.<name>`**: one per OpenAI-compatible server.

| Key | Default | Description |
| --- | --- | --- |
| `url` | required | Base URL including `/v1`, e.g. `http://vllm:8000/v1` |
| `api_key` | none | Sent upstream as `Authorization: Bearer` (`vllm serve --api-key`) |
| `timeout` | `60` | Seconds per read/write. This is not a whole-request deadline, so long streams are fine. |
| `connect_timeout` | `5` | Seconds to connect. Keep it low so failover is quick. |
| `max_connections` | `100` | Connection pool size; size it to the server's concurrent-sequence limit |

**`models.<public-name>`**: the name clients send as `model`.

| Key | Default | Description |
| --- | --- | --- |
| `backend` | required | Primary backend name |
| `fallback` | none | Backend tried on connect errors and 5xx responses |
| `upstream_model` | public name | Model name sent upstream, to both primary and fallback |

**`api_keys[]`**: at least one is required.

| Key | Description |
| --- | --- |
| `name` | Unique label used in metrics and as the rate-limit bucket id |
| `key` | The secret; must be at least 16 characters. Usually `${SOME_ENV_VAR}`. |
| `rate_limit` | Optional per-key override of the global `rate_limit` |

**`rate_limit`**: the default token bucket per key. Omit it to disable limiting.

| Key | Description |
| --- | --- |
| `requests_per_minute` | Refill rate |
| `burst` | Bucket capacity: how many requests can arrive at once |

## API

| Method and path | Auth | Description |
| --- | --- | --- |
| `POST /v1/chat/completions` | key | OpenAI chat completions, streaming or not |
| `GET /v1/models` | key | Models from the config, in OpenAI list format |
| `GET /healthz` | none | Liveness: the process is up |
| `GET /readyz` | none | Readiness: `200` if at least one backend answers `GET /models`. The body shows each backend's state. |
| `GET /metrics` | none | Prometheus exposition |

Errors use the OpenAI shape `{"error": {"message", "type", "code"}}`, so SDKs raise the expected
exceptions. Every proxied response carries `x-gateway-backend`, which names the backend that
answered and makes failover visible.

## Metrics reference

| Metric | Type | Labels | Description |
| --- | --- | --- | --- |
| `llm_gateway_requests_total` | counter | `model`, `backend`, `status` | Routed chat completions by the final status returned to the client |
| `llm_gateway_request_duration_seconds` | histogram | `model`, `backend` | End-to-end latency. For streams this runs until the last chunk. |
| `llm_gateway_time_to_first_token_seconds` | histogram | `model`, `backend` | Request start to the first SSE event that carries `content` or `tool_calls` |
| `llm_gateway_prompt_tokens_total` | counter | `model`, `backend` | From upstream `usage.prompt_tokens` |
| `llm_gateway_completion_tokens_total` | counter | `model`, `backend` | From upstream `usage.completion_tokens` |
| `llm_gateway_upstream_errors_total` | counter | `backend`, `reason` | Failed attempts: `connect`, `timeout`, `transport`, `stream`, or `http_<5xx>` |
| `llm_gateway_rate_limited_total` | counter | `key` | `429`s per API key name |

Label values come only from the config. A request for an unknown model is rejected before any
metric is touched, so clients cannot inflate label cardinality.

Useful queries (these are also on the Grafana dashboard):

```promql
# p95 time to first token per model
histogram_quantile(0.95, sum by (le, model) (rate(llm_gateway_time_to_first_token_seconds_bucket[5m])))
# completion tokens per second
sum by (model) (rate(llm_gateway_completion_tokens_total[5m]))
# failed upstream attempts, including ones that failover recovered from
sum by (backend, reason) (rate(llm_gateway_upstream_errors_total[5m]))
```

## Design decisions

- **Passthrough, not re-modelling.** Request bodies are forwarded unchanged except for `model`.
  Responses and SSE streams go back byte-for-byte. New OpenAI parameters (tools,
  `response_format`, and so on) work without changes to the gateway.
- **Fail over only when it is safe.** A connect error means the upstream never saw the request, and a
  5xx means it gave up, so the gateway retries those on the fallback. A **read timeout** returns `504`
  and does not fail over, because the upstream may still be generating and a retry would double the
  GPU load. Once a stream has started, the headers are already sent; a mid-stream failure ends the
  stream and is counted as `reason="stream"`.
- **The same model name on every backend.** Failover sends the same `upstream_model` to the
  fallback. vLLM's `--served-model-name` lets the GPU and CPU servers agree on one name, which keeps
  the config simple.
- **Per-read timeouts, short connect timeouts.** LLM responses can take minutes. A total deadline
  would cut off healthy streams, so `timeout` limits the gap between reads. Connect timeouts are
  short so a dead node is skipped fast.
- **Client disconnects abort the upstream.** When a client goes away, the gateway closes the
  upstream connection inside a shielded cancel scope. vLLM then stops generating for that request
  instead of burning GPU time on output nobody will read.
- **TTFT is measured at the gateway.** It includes network and upstream queueing, so it is the
  number a user feels. It will be higher than vLLM's own `vllm:time_to_first_token_seconds`. Once
  the first token is seen, the relay only decodes events containing `"usage"`, which keeps
  per-chunk overhead low.
- **Stream token counts need `stream_options.include_usage`.** The gateway records `usage`
  whenever the upstream sends it. It does not inject the option itself, because that adds a final
  chunk with an empty `choices` list, which some clients don't handle. Non-streaming responses
  always include usage.
- **In-memory rate limiting.** Buckets live in the gateway process, so they are exact for a single
  replica. **With N replicas, a key effectively gets N times its limit.** The limiter counts
  requests, not tokens. See the roadmap.
- **`/metrics` and health endpoints are unauthenticated**, as scrapers and probes expect. Expose
  only `/v1/*` publicly, for example through your ingress, and keep the rest on the internal
  network.

## Roadmap

- Shared rate-limit state (Redis) so limits hold across replicas; token-based quotas per key.
- Per-key usage metrics for chargeback.
- Passthrough for `/v1/completions` and `/v1/embeddings`.
- Several replicas per model with least-outstanding-requests balancing and a circuit breaker.
- Opt-in `include_usage` injection with the extra chunk stripped before it reaches the client.
- OpenTelemetry traces and config hot-reload.

## License

[MIT](LICENSE)
