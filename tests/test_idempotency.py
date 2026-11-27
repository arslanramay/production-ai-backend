import httpx
import pytest

from app.errors import AppError
from app.idempotency import IdempotencyStore
from app.security import key_id
from tests.conftest import API_KEY, AUTH, OTHER_AUTH, AppFactory, chat_body, client_for
from tests.doubles import ScriptedProvider, rejected


def _with_key(key: str, headers: dict[str, str] = AUTH) -> dict[str, str]:
    return {**headers, "Idempotency-Key": key}


async def test_replay_returns_stored_response_without_calling_provider(
    app_factory: AppFactory,
) -> None:
    provider = ScriptedProvider()
    app = app_factory(provider=provider)
    async with client_for(app) as client:
        first = await client.post("/v1/chat", json=chat_body(), headers=_with_key("order-1"))
        replay = await client.post("/v1/chat", json=chat_body(), headers=_with_key("order-1"))

    assert first.status_code == 200
    assert replay.status_code == 200
    assert replay.json() == first.json()
    assert replay.headers["idempotent-replayed"] == "true"
    assert "idempotent-replayed" not in first.headers
    assert provider.calls == 1
    stored = app.state.services.idempotency.stored(key_id(API_KEY), "order-1")
    assert stored == first.json()


async def test_same_key_with_different_body_returns_422(client: httpx.AsyncClient) -> None:
    await client.post("/v1/chat", json=chat_body("first"), headers=_with_key("k"))

    response = await client.post("/v1/chat", json=chat_body("second"), headers=_with_key("k"))

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "idempotency_key_reused"


async def test_same_key_from_another_api_key_is_independent(app_factory: AppFactory) -> None:
    provider = ScriptedProvider()
    async with client_for(app_factory(provider=provider)) as client:
        mine = await client.post("/v1/chat", json=chat_body(), headers=_with_key("k"))
        theirs = await client.post("/v1/chat", json=chat_body(), headers=_with_key("k", OTHER_AUTH))

    assert theirs.status_code == 200
    assert theirs.json()["id"] != mine.json()["id"]
    assert provider.calls == 2


async def test_failed_request_releases_key_so_retry_runs(app_factory: AppFactory) -> None:
    provider = ScriptedProvider(script=[rejected()])
    app = app_factory(provider=provider)
    async with client_for(app) as client:
        failed = await client.post("/v1/chat", json=chat_body(), headers=_with_key("k"))
        retried = await client.post("/v1/chat", json=chat_body(), headers=_with_key("k"))

    assert failed.status_code == 502
    assert retried.status_code == 200
    assert "idempotent-replayed" not in retried.headers
    assert provider.calls == 2


async def test_overlong_idempotency_key_returns_400(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/chat", json=chat_body(), headers=_with_key("x" * 256))

    assert response.status_code == 400
    assert response.json()["detail"]["code"] == "invalid_idempotency_key"


def test_store_second_begin_while_in_flight_raises_409() -> None:
    store = IdempotencyStore(ttl_seconds=60)
    store.begin("owner", "k", "fp")

    with pytest.raises(AppError) as excinfo:
        store.begin("owner", "k", "fp")

    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "idempotency_in_progress"


def test_store_entry_expires_after_ttl() -> None:
    now = [0.0]
    store = IdempotencyStore(ttl_seconds=60, clock=lambda: now[0])
    store.begin("owner", "k", "fp")
    store.complete("owner", "k", {"id": "chat_1"})
    assert store.begin("owner", "k", "fp") == {"id": "chat_1"}

    now[0] = 61.0

    assert store.begin("owner", "k", "fp") is None
    assert store.stored("owner", "k") is None
