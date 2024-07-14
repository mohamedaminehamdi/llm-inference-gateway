from collections.abc import Callable, Iterator

import pytest
import respx
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from llm_gateway.app import create_app
from llm_gateway.config import Config

API_KEY = "test-key-0123456789"
LIMITED_KEY = "limited-key-0123456789"
PRIMARY = "http://primary.test/v1"
SECONDARY = "http://secondary.test/v1"

CONFIG = {
    "backends": {"primary": {"url": PRIMARY}, "secondary": {"url": SECONDARY}},
    "models": {
        "llama": {"backend": "primary", "fallback": "secondary", "upstream_model": "llama3.2:1b"},
        "solo": {"backend": "secondary"},
    },
    "api_keys": [
        {"name": "tester", "key": API_KEY},
        {
            "name": "limited",
            "key": LIMITED_KEY,
            "rate_limit": {"requests_per_minute": 1, "burst": 2},
        },
    ],
}


@pytest.fixture
def upstream() -> Iterator[respx.MockRouter]:
    """Fake upstreams: any request to an unmocked URL fails the test."""
    with respx.mock(assert_all_called=False) as router:
        yield router

