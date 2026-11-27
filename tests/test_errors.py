import json

import httpx
import pytest

from tests.conftest import AUTH, AppFactory, chat_body, client_for
from tests.doubles import ScriptedProvider


async def test_unknown_route_returns_404_in_standard_shape(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope")

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


async def test_validation_error_does_not_echo_user_input(client: httpx.AsyncClient) -> None:
    body = {"messages": [{"role": "user", "content": "private text", "extra": "also private"}]}

    response = await client.post("/v1/chat", json=body, headers=AUTH)

    assert response.status_code == 422
    assert response.json()["detail"]["code"] == "validation_error"
    assert "private" not in response.text


async def test_unexpected_exception_returns_generic_500_and_logs_cause(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    provider = ScriptedProvider(script=[RuntimeError("db password is hunter2")])
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    assert response.status_code == 500
    assert response.json() == {
        "detail": {"code": "internal_error", "message": "Something went wrong on our side."}
    }
    assert "hunter2" not in response.text
    assert "Traceback" not in response.text
    assert response.headers["x-request-id"]

    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    error_line = next(line for line in logs if line["event"] == "unhandled_error")
    assert error_line["request_id"] == response.headers["x-request-id"]
    assert "RuntimeError" in error_line["exc"]
