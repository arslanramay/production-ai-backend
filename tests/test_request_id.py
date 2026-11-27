import json
import re

import httpx
import pytest

from tests.conftest import AUTH, AppFactory, chat_body, client_for


def _log_lines(captured: str) -> list[dict[str, object]]:
    return [json.loads(line) for line in captured.splitlines() if line.startswith("{")]


async def test_response_gets_generated_request_id(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")

    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])


async def test_valid_incoming_request_id_is_echoed(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": "trace-abc.123"})

    assert response.headers["x-request-id"] == "trace-abc.123"


@pytest.mark.parametrize("bad", ["has space", "x" * 65, 'quote"inject'])
async def test_unsafe_incoming_request_id_is_replaced(client: httpx.AsyncClient, bad: str) -> None:
    response = await client.get("/healthz", headers={"X-Request-ID": bad})

    assert response.headers["x-request-id"] != bad
    assert re.fullmatch(r"[0-9a-f]{32}", response.headers["x-request-id"])


async def test_log_lines_are_json_and_carry_request_id(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    async with client_for(app_factory()) as client:
        await client.post("/v1/chat", json=chat_body(), headers={**AUTH, "X-Request-ID": "req-42"})

    lines = _log_lines(capsys.readouterr().out)
    by_event = {line["event"]: line for line in lines}
    assert by_event["request_completed"]["request_id"] == "req-42"
    assert by_event["request_completed"]["status"] == 200
    assert by_event["usage_recorded"]["request_id"] == "req-42"


async def test_logs_never_contain_api_key_or_prompt_text(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    secret_prompt = "my account number is 99-SECRET-1234, what is the capital of France?"
    async with client_for(app_factory()) as client:
        await client.post("/v1/chat", json=chat_body(secret_prompt), headers=AUTH)

    out = capsys.readouterr().out
    assert "99-SECRET-1234" not in out
    assert AUTH["Authorization"].split()[1] not in out
