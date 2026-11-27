"""Per-key rate limiting with a token bucket.

This keeps state in process memory, which is correct only while you run a single
process. With several workers or containers each one keeps its own buckets and the
real limit multiplies. To share one limit across instances, move the bucket into Redis
(ElastiCache on AWS): a short Lua script that reads the bucket, refills it from the
elapsed time and takes a token, run atomically with `EVALSHA`, keyed by the API key ID
with a TTL so idle buckets expire. The `RateLimiter.check` signature stays the same.
"""

import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from app.errors import AppError


@dataclass
class _Bucket:
    tokens: float
    updated_at: float


class RateLimiter:
    """Allows `capacity` requests per `window_seconds` per key, refilling continuously.

    A token bucket (rather than a fixed window) lets a client burst up to the full
    capacity but stops the double burst a fixed window allows at the window boundary.
    """

    def __init__(
        self,
        capacity: int,
        window_seconds: float,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._capacity = float(capacity)
        self._refill_per_second = capacity / window_seconds
        self._clock = clock
        # Keys come from the configured API keys, so this dict cannot grow without bound.
        self._buckets: dict[str, _Bucket] = {}

    def check(self, key: str) -> None:
        """Take one token for `key`.

        Raises:
            AppError: 429 with a `Retry-After` header when the bucket is empty.
        """
        now = self._clock()
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = self._buckets[key] = _Bucket(tokens=self._capacity, updated_at=now)
        else:
            elapsed = now - bucket.updated_at
            bucket.tokens = min(self._capacity, bucket.tokens + elapsed * self._refill_per_second)
            bucket.updated_at = now

        if bucket.tokens >= 1:
            bucket.tokens -= 1
            return

        retry_after = math.ceil((1 - bucket.tokens) / self._refill_per_second)
        raise AppError(
            429,
            "rate_limited",
            "Too many requests for this API key. Slow down and retry later.",
            headers={"Retry-After": str(retry_after)},
        )
