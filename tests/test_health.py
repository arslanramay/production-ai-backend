import json

import httpx
import pytest

from tests.conftest import AppFactory, client_for
from tests.doubles import ScriptedProvider


async def test_healthz_without_api_key_returns_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_with_ready_provider_returns_ready(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "provider": "fake"}


async def test_readyz_with_unready_provider_returns_503(app_factory: AppFactory) -> None:
    async with client_for(app_factory(provider=ScriptedProvider(ready=False))) as client:
        response = await client.get("/readyz")

    assert response.status_code == 503
    assert response.json() == {"status": "not_ready", "provider": "scripted"}


async def test_lifespan_warns_without_keys_and_closes_provider(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    provider = ScriptedProvider()
    app = app_factory(provider=provider, api_keys="")

    async with app.router.lifespan_context(app):
        assert provider.closed is False

    assert provider.closed is True
    events = [json.loads(line)["event"] for line in capsys.readouterr().out.splitlines()]
    assert "no_api_keys_configured" in events
