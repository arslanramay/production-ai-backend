import asyncio
import json

import pytest

from app.providers.base import ProviderError
from app.providers.resilience import RetryPolicy, call_with_retries
from tests.conftest import AUTH, AppFactory, chat_body, client_for, instant_policy
from tests.doubles import ScriptedProvider, rejected, unavailable


class Recorder:
    def __init__(self) -> None:
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)


def _policy(recorder: Recorder, max_retries: int = 3, timeout: float = 1.0) -> RetryPolicy:
    return RetryPolicy(
        max_retries=max_retries,
        base_delay=0.5,
        max_delay=1.5,
        timeout=timeout,
        sleep=recorder.sleep,
        rand=lambda _low, high: high,  # always the ceiling, so the schedule is checkable
    )


async def test_retries_transient_errors_with_capped_exponential_backoff() -> None:
    recorder = Recorder()
    failures = [unavailable(), unavailable(), unavailable()]

    async def operation() -> str:
        if failures:
            raise failures.pop()
        return "ok"

    outcome = await call_with_retries(operation, _policy(recorder))

    assert outcome.value == "ok"
    assert outcome.attempts == 4
    assert recorder.sleeps == [0.5, 1.0, 1.5]  # 0.5 * 2^n, capped at max_delay


def test_jitter_draws_between_zero_and_the_ceiling() -> None:
    bounds: list[tuple[float, float]] = []

    def rand(low: float, high: float) -> float:
        bounds.append((low, high))
        return low

    policy = RetryPolicy(max_retries=3, base_delay=0.5, max_delay=1.5, timeout=1, rand=rand)

    assert [policy.delay_for(n) for n in range(3)] == [0.0, 0.0, 0.0]
    assert bounds == [(0.0, 0.5), (0.0, 1.0), (0.0, 1.5)]


async def test_non_retryable_error_is_raised_immediately() -> None:
    recorder = Recorder()
    calls = 0

    async def operation() -> str:
        nonlocal calls
        calls += 1
        raise rejected()

    with pytest.raises(ProviderError):
        await call_with_retries(operation, _policy(recorder))

    assert calls == 1
    assert recorder.sleeps == []


async def test_gives_up_after_max_retries() -> None:
    recorder = Recorder()
    calls = 0

    async def operation() -> str:
        nonlocal calls
        calls += 1
        raise unavailable()

    with pytest.raises(ProviderError):
        await call_with_retries(operation, _policy(recorder, max_retries=2))

    assert calls == 3


async def test_slow_attempt_times_out_and_is_retried() -> None:
    recorder = Recorder()
    calls = 0

    async def operation() -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            await asyncio.sleep(1)
        return "ok"

    outcome = await call_with_retries(operation, _policy(recorder, timeout=0.05))

    assert outcome.value == "ok"
    assert outcome.attempts == 2


async def test_chat_recovers_from_transient_failure_and_logs_attempts(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    provider = ScriptedProvider(script=[unavailable()])
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 200
    assert provider.calls == 2
    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    usage = next(line for line in logs if line["event"] == "usage_recorded")
    assert usage["attempts"] == 2
    assert usage["outcome"] == "ok"


async def test_chat_when_provider_stays_down_returns_503(app_factory: AppFactory) -> None:
    provider = ScriptedProvider(script=[unavailable()] * 3)
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "provider_unavailable"
    assert provider.calls == 3


async def test_chat_when_provider_rejects_returns_502_without_retry(
    app_factory: AppFactory,
) -> None:
    provider = ScriptedProvider(script=[rejected()])
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 502
    assert response.json()["detail"]["code"] == "provider_error"
    assert provider.calls == 1


async def test_chat_when_provider_is_too_slow_returns_504(app_factory: AppFactory) -> None:
    provider = ScriptedProvider(delay_seconds=0.5)
    app = app_factory(provider=provider, retry_policy=instant_policy(max_retries=1, timeout=0.05))
    async with client_for(app) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 504
    assert response.json()["detail"]["code"] == "provider_timeout"
    assert provider.calls == 2
