"""Token-bucket rate limiting, one bucket per API key."""

import time
from dataclasses import dataclass, field


# ponytail: buckets live in process memory, so N replicas allow N x the configured rate.
# Move the state to Redis (or rate-limit at the ingress) before scaling out.
@dataclass
class TokenBucket:
    rate: float  # tokens refilled per second
    capacity: float  # burst size
    updated: float = field(default_factory=time.monotonic)
    tokens: float = field(init=False)

    def __post_init__(self) -> None:
        self.tokens = self.capacity

    def acquire(self, now: float | None = None) -> float:
        """Take one token. Returns 0 on success, else the seconds until one is available."""
        now = time.monotonic() if now is None else now
        self.tokens = min(self.capacity, self.tokens + (now - self.updated) * self.rate)
        self.updated = now
        if self.tokens >= 1:
            self.tokens -= 1
            return 0.0
        return (1 - self.tokens) / self.rate
