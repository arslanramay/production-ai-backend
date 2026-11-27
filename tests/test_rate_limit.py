import pytest

from app.errors import AppError
from app.rate_limit import RateLimiter
from tests.conftest import AUTH, OTHER_AUTH, AppFactory, chat_body, client_for


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def test_rate_limiter_over_capacity_raises_429_with_retry_after() -> None:
    clock = FakeClock()
    limiter = RateLimiter(capacity=2, window_seconds=10, clock=clock)
    limiter.check("k")
    limiter.check("k")

    with pytest.raises(AppError) as excinfo:
        limiter.check("k")

    assert excinfo.value.status_code == 429
    assert excinfo.value.code == "rate_limited"
    # Two tokens per ten seconds: one token comes back after five seconds.
    assert excinfo.value.headers == {"Retry-After": "5"}


def test_rate_limiter_after_refill_allows_again() -> None:
    clock = FakeClock()
    limiter = RateLimiter(capacity=2, window_seconds=10, clock=clock)
    limiter.check("k")
    limiter.check("k")

    clock.now += 5
    limiter.check("k")

    with pytest.raises(AppError):
        limiter.check("k")


def test_rate_limiter_keys_have_separate_buckets() -> None:
    limiter = RateLimiter(capacity=1, window_seconds=60, clock=FakeClock())
    limiter.check("a")

    limiter.check("b")
    with pytest.raises(AppError):
        limiter.check("a")


async def test_chat_over_limit_returns_429_for_that_key_only(app_factory: AppFactory) -> None:
    app = app_factory(clock=FakeClock(), rate_limit_requests=2, rate_limit_window_seconds=60)
    async with client_for(app) as client:
        first = await client.post("/v1/chat", json=chat_body(), headers=AUTH)
        second = await client.post("/v1/chat", json=chat_body(), headers=AUTH)
        third = await client.post("/v1/chat", json=chat_body(), headers=AUTH)
        other_key = await client.post("/v1/chat", json=chat_body(), headers=OTHER_AUTH)

    assert (first.status_code, second.status_code) == (200, 200)
    assert third.status_code == 429
    assert third.json()["detail"]["code"] == "rate_limited"
    assert third.headers["retry-after"] == "30"
    assert other_key.status_code == 200


async def test_rejected_anonymous_requests_do_not_use_up_a_bucket(app_factory: AppFactory) -> None:
    app = app_factory(clock=FakeClock(), rate_limit_requests=1)
    async with client_for(app) as client:
        for _ in range(3):
            await client.post("/v1/chat", json=chat_body(), headers={"Authorization": "Bearer x"})
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 200
