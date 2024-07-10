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

