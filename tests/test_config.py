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

