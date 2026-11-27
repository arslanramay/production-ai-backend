from collections.abc import AsyncIterator, Callable
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from app.config import Settings
from app.main import create_app
from app.providers.base import Provider
from app.providers.resilience import RetryPolicy

API_KEY = "test-key-alpha"
OTHER_API_KEY = "test-key-bravo"
AUTH = {"Authorization": f"Bearer {API_KEY}"}
OTHER_AUTH = {"Authorization": f"Bearer {OTHER_API_KEY}"}


async def _no_sleep(_: float) -> None:
    return None


def make_settings(**overrides: Any) -> Settings:
    """Settings for tests. `_env_file=None` keeps a developer's .env out of the run."""
    values: dict[str, Any] = {"api_keys": f"{API_KEY},{OTHER_API_KEY}", **overrides}
    return Settings(_env_file=None, **values)  # type: ignore[call-arg]


def instant_policy(max_retries: int = 2, timeout: float = 1.0) -> RetryPolicy:
    """A retry policy that never really sleeps, so retry tests stay fast."""
    return RetryPolicy(
        max_retries=max_retries,
        base_delay=0.1,
        max_delay=1.0,
        timeout=timeout,
        sleep=_no_sleep,
        rand=lambda _low, high: high,
    )


AppFactory = Callable[..., FastAPI]


@pytest.fixture
def app_factory() -> AppFactory:
    def build(
        provider: Provider | None = None,
        retry_policy: RetryPolicy | None = None,
        clock: Callable[[], float] | None = None,
        **setting_overrides: Any,
    ) -> FastAPI:
        return create_app(
            make_settings(**setting_overrides),
            provider=provider,
            retry_policy=retry_policy or instant_policy(),
            clock=clock,
        )

    return build


def client_for(app: FastAPI) -> httpx.AsyncClient:
    # raise_app_exceptions=False lets the 500 path be tested as a client would see it.
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    return httpx.AsyncClient(transport=transport, base_url="http://test")


@pytest.fixture
async def client(app_factory: AppFactory) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(app_factory()) as c:
        yield c


def chat_body(content: str = "What is the capital of France?", **extra: Any) -> dict[str, Any]:
    return {"messages": [{"role": "user", "content": content}], **extra}
