from pathlib import Path

import pytest
from pydantic import ValidationError

from llm_gateway.config import Config, load_config

from .conftest import CONFIG

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize("path", ["config.example.yaml", "deploy/gateway.yaml"])
def test_shipped_configs_are_valid(path, monkeypatch):
    for var in ("GATEWAY_API_KEY", "WEB_APP_API_KEY", "BATCH_API_KEY"):
        monkeypatch.setenv(var, f"{var.lower()}-0123456789")
    config = load_config(ROOT / path)
    assert config.models


def test_env_interpolation(tmp_path, monkeypatch):
    monkeypatch.setenv("MY_KEY", "from-env-0123456789")
    monkeypatch.delenv("UNSET_URL", raising=False)
    path = tmp_path / "config.yaml"
    path.write_text(
        "backends: {b: {url: '${UNSET_URL:-http://localhost:8000/v1}'}}\n"
        "models: {m: {backend: b}}\n"
        "api_keys: [{name: k, key: '${MY_KEY}'}]\n"
    )
    config = load_config(path)
    assert config.backends["b"].url == "http://localhost:8000/v1"
    assert config.api_keys[0].key == "from-env-0123456789"


def test_missing_env_var_fails_loudly(tmp_path, monkeypatch):
    monkeypatch.delenv("NOPE", raising=False)
    path = tmp_path / "config.yaml"
    path.write_text("api_keys: [{name: k, key: '${NOPE}'}]\n")
    with pytest.raises(ValueError, match="NOPE"):
        load_config(path)


@pytest.mark.parametrize(
    "change",
    [
        {"models": {"m": {"backend": "missing"}}},
        {"models": {"m": {"backend": "primary", "fallback": "missing"}}},
        {"api_keys": []},
        {"api_keys": [{"name": "short", "key": "too-short"}]},
    ],
)
def test_invalid_config_is_rejected(change):
    with pytest.raises(ValidationError):
        Config.model_validate({**CONFIG, **change})
