"""Timeouts and retries with exponential backoff and full jitter around provider calls."""

import asyncio
import logging
import random
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from app.providers.base import ProviderError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RetryPolicy:
    """How many times to retry and how long to wait. `sleep` and `rand` exist for tests."""

    max_retries: int
    base_delay: float
    max_delay: float
    timeout: float
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    rand: Callable[[float, float], float] = field(default=random.uniform)

    def delay_for(self, retry_number: int) -> float:
        """Full jitter: a random wait between zero and the capped exponential delay.

        Without jitter, every client that failed at the same moment retries at the same
        moment too, and the provider gets the same spike again.
        """
        ceiling = min(self.max_delay, self.base_delay * (2**retry_number))
        return self.rand(0.0, ceiling)


@dataclass
class RetryOutcome[T]:
    value: T
    attempts: int


def is_retryable(exc: BaseException) -> bool:
    """Timeouts and provider errors marked retryable get another attempt; nothing else does."""
    if isinstance(exc, TimeoutError):
        return True
    return isinstance(exc, ProviderError) and exc.retryable


async def call_with_retries[T](
    operation: Callable[[], Awaitable[T]], policy: RetryPolicy
) -> RetryOutcome[T]:
    """Run `operation` under a per-attempt timeout, retrying transient failures.

    Raises:
        TimeoutError: the last attempt timed out.
        ProviderError: the last attempt failed, or failed in a way not worth retrying.
    """
    attempt = 0
    while True:
        attempt += 1
        try:
            async with asyncio.timeout(policy.timeout):
                value = await operation()
            return RetryOutcome(value=value, attempts=attempt)
        except (TimeoutError, ProviderError) as exc:
            if not is_retryable(exc) or attempt > policy.max_retries:
                raise
            delay = policy.delay_for(attempt - 1)
            logger.warning(
                "provider_retry",
                extra={
                    "attempt": attempt,
                    "delay_s": round(delay, 3),
                    "error": type(exc).__name__,
                    "status": getattr(exc, "status_code", None),
                },
            )
            await policy.sleep(delay)
