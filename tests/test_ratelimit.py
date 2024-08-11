import pytest

from llm_gateway.ratelimit import TokenBucket


def test_token_bucket_refills_at_rate():
    bucket = TokenBucket(rate=2.0, capacity=2, updated=0.0)  # 2 tokens/s, burst 2
    assert bucket.acquire(now=0.0) == 0
    assert bucket.acquire(now=0.0) == 0
    assert bucket.acquire(now=0.0) == pytest.approx(0.5)  # empty: next token in 0.5s
    assert bucket.acquire(now=0.5) == 0
    assert bucket.acquire(now=10.0) == 0  # refill is capped at capacity...
    assert bucket.acquire(now=10.0) == 0
    assert bucket.acquire(now=10.0) > 0  # ...so a long idle period does not bank tokens
