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

