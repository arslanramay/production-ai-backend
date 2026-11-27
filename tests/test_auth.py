import httpx
import pytest

from app.security import ApiKeyAuthenticator, key_id
from tests.conftest import API_KEY, AUTH, OTHER_API_KEY, AppFactory, chat_body, client_for


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer wrong-key"},
        {"Authorization": API_KEY},  # key without the Bearer scheme
        {"Authorization": "Basic dGVzdDp0ZXN0"},
        {"Authorization": "Bearer "},
    ],
    ids=["missing", "unknown-key", "no-scheme", "basic-scheme", "empty-token"],
)
@pytest.mark.parametrize("path", ["/v1/chat", "/v1/chat/stream"])
async def test_chat_routes_without_valid_key_return_401(
    client: httpx.AsyncClient, headers: dict[str, str], path: str
) -> None:
    response = await client.post(path, json=chat_body(), headers=headers)

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "unauthorized"
    assert response.headers["www-authenticate"] == "Bearer"


async def test_chat_with_valid_key_returns_200(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 200


async def test_chat_with_no_keys_configured_rejects_everyone(app_factory: AppFactory) -> None:
    async with client_for(app_factory(api_keys="")) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 401
    assert response.json()["detail"]["code"] == "unauthorized"


async def test_invalid_body_without_key_returns_401_not_422(client: httpx.AsyncClient) -> None:
    # Anonymous callers learn nothing about the API's validation rules.
    response = await client.post("/v1/chat", json={"nope": True})

    assert response.status_code == 401


def test_authenticator_accepts_every_configured_key() -> None:
    from pydantic import SecretStr

    auth = ApiKeyAuthenticator([SecretStr(API_KEY), SecretStr(OTHER_API_KEY)])

    assert auth.authenticate(f"Bearer {OTHER_API_KEY}").key_id == key_id(OTHER_API_KEY)
    assert auth.authenticate(f"bearer {API_KEY}").key_id == key_id(API_KEY)


def test_key_id_does_not_contain_the_key() -> None:
    identifier = key_id(API_KEY)

    assert API_KEY not in identifier
    assert len(identifier) == 12
