import json
from typing import Any

import httpx

from app.providers.fake import answer_for
from tests.conftest import AUTH, AppFactory, chat_body, client_for
from tests.doubles import ScriptedProvider, unavailable

QUESTION = "What is the capital of France?"


def parse_sse(text: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for frame in text.strip().split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines())
        events.append((fields["event"], json.loads(fields["data"])))
    return events


async def test_stream_sends_tokens_then_done_with_usage(client: httpx.AsyncClient) -> None:
    response = await client.post("/v1/chat/stream", json=chat_body(QUESTION), headers=AUTH)

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-request-id"]
    events = parse_sse(response.text)
    names = [name for name, _ in events]
    assert names[-1] == "done"
    assert set(names[:-1]) == {"token"}
    assert "".join(data["text"] for name, data in events if name == "token") == answer_for(QUESTION)
    usage = events[-1][1]["usage"]
    assert usage["total_tokens"] == usage["prompt_tokens"] + usage["completion_tokens"]


async def test_stream_retries_before_first_token(app_factory: AppFactory) -> None:
    provider = ScriptedProvider(script=[unavailable()])
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat/stream", json=chat_body(QUESTION), headers=AUTH)

    assert response.status_code == 200
    assert parse_sse(response.text)[-1][0] == "done"
    assert provider.calls == 2


async def test_stream_failing_before_first_token_returns_json_error(
    app_factory: AppFactory,
) -> None:
    provider = ScriptedProvider(script=[unavailable()] * 3)
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat/stream", json=chat_body(QUESTION), headers=AUTH)

    assert response.status_code == 503
    assert response.headers["content-type"] == "application/json"
    assert response.json()["detail"]["code"] == "provider_unavailable"


async def test_stream_failing_midway_ends_with_error_event_and_no_retry(
    app_factory: AppFactory,
) -> None:
    provider = ScriptedProvider(fail_mid_stream=unavailable())
    async with client_for(app_factory(provider=provider)) as client:
        response = await client.post("/v1/chat/stream", json=chat_body(QUESTION), headers=AUTH)

    events = parse_sse(response.text)
    assert response.status_code == 200
    assert [name for name, _ in events] == ["token", "token", "error"]
    assert events[-1][1] == {
        "code": "provider_unavailable",
        "message": "The model provider is unavailable.",
    }
    assert provider.calls == 1
