"""Configuration schema and YAML loader with ${ENV} interpolation."""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field, model_validator

# ${VAR} (required) or ${VAR:-default}
_ENV_REF = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


class Backend(BaseModel):
    """An OpenAI-compatible upstream, e.g. `vllm serve` or Ollama's /v1 API."""

    url: str  # base URL including the /v1 prefix
    api_key: str | None = None  # sent upstream as a Bearer token
    timeout: float = Field(60.0, gt=0)  # per read/write, so long streams are not cut off
    connect_timeout: float = Field(5.0, gt=0)  # keep low so failover is quick
    max_connections: int = Field(100, gt=0)  # upper bound on concurrent requests to this backend


class Route(BaseModel):
    """Where a public model name is served."""

    backend: str
    fallback: str | None = None  # tried on connect errors and 5xx responses
    upstream_model: str | None = None  # name sent upstream; defaults to the public name


class RateLimit(BaseModel):
    requests_per_minute: float = Field(gt=0)
    burst: int = Field(gt=0)


class APIKey(BaseModel):
    name: str  # used as the metrics label and rate-limit bucket id; never the secret
    key: str = Field(min_length=16, repr=False)
    rate_limit: RateLimit | None = None  # overrides the global default


class Config(BaseModel):
    backends: dict[str, Backend]
    models: dict[str, Route]
    api_keys: list[APIKey] = Field(min_length=1)
    rate_limit: RateLimit | None = None  # default per-key limit; None disables limiting

    @model_validator(mode="after")
    def _check_references(self) -> Config:
        for model, route in self.models.items():
            for ref in (route.backend, route.fallback):
                if ref is not None and ref not in self.backends:
                    raise ValueError(f"model {model!r} references unknown backend {ref!r}")
        names = [k.name for k in self.api_keys]
        if len(set(names)) != len(names):
            raise ValueError("api_keys names must be unique")
        if len({k.key for k in self.api_keys}) != len(self.api_keys):
            raise ValueError("api_keys values must be unique")
        return self


def _substitute(match: re.Match[str]) -> str:
    name, default = match.group(1), match.group(2)
    value = os.environ.get(name, default)
    if value is None:
        raise ValueError(f"environment variable {name} is referenced in the config but not set")
    return value


def _expand(node: Any) -> Any:
    # Expand after parsing so env values can never change the YAML structure.
    if isinstance(node, str):
        return _ENV_REF.sub(_substitute, node)
    if isinstance(node, dict):
        return {key: _expand(value) for key, value in node.items()}
    if isinstance(node, list):
        return [_expand(value) for value in node]
    return node


def load_config(path: str | Path) -> Config:
    return Config.model_validate(_expand(yaml.safe_load(Path(path).read_text())))
