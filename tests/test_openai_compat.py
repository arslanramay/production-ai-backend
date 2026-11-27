"""The OpenAI-compatible adapter against `httpx.MockTransport`: no server, no network.

These pin the request we send and how we read responses. They cannot prove that a
particular server (Ollama, vLLM, OpenAI) behaves as mocked; see the README for a
manual check against a local Ollama.
"""

import json
from collections.abc import Callable

import httpx
import pytest

from app.providers.base import GenerationParams, Message, ProviderError
from app.providers.openai_compat import OpenAICompatibleProvider

MESSAGES = [Message(role="system", content="Be brief."), Message(role="user", content="Hi")]
PARAMS = GenerationParams(model="qwen3:8b", max_tokens=64, temperature=0.2)


def provider_with(handler: Callable[[httpx.Request], httpx.Response]) -> OpenAICompatibleProvider:
    return OpenAICompatibleProvider(
        base_url="http://llm.test/v1",
        api_key="sk-test",
        transport=httpx.MockTransport(handler),
    )


async def test_complete_sends_openai_body_and_reads_answer_and_usage() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "Hello!"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 3},
            },
        )

    completion = await provider_with(handler).complete(MESSAGES, PARAMS)

    assert completion.text == "Hello!"
    assert completion.finish_reason == "stop"
    assert (completion.tokens.prompt_tokens, completion.tokens.completion_tokens) == (12, 3)
    assert completion.tokens.estimated is False
    request = seen[0]
    assert str(request.url) == "http://llm.test/v1/chat/completions"
    assert request.headers["authorization"] == "Bearer sk-test"
    body = json.loads(request.content)
    assert body["model"] == "qwen3:8b"
    assert body["max_tokens"] == 64
    assert body["stream"] is False
    assert body["messages"] == [
        {"role": "system", "content": "Be brief."},
        {"role": "user", "content": "Hi"},
    ]


async def test_complete_without_usage_falls_back_to_estimate() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "Hello there"}}]})

    completion = await provider_with(handler).complete(MESSAGES, PARAMS)

    assert completion.tokens.estimated is True
    assert completion.tokens.completion_tokens > 0


@pytest.mark.parametrize(
    ("status", "retryable"), [(429, True), (500, True), (503, True), (400, False), (401, False)]
)
async def test_complete_http_error_is_classified(status: int, retryable: bool) -> None:
    provider = provider_with(lambda _: httpx.Response(status, json={"error": "x"}))

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(MESSAGES, PARAMS)

    assert excinfo.value.retryable is retryable
    assert excinfo.value.status_code == status


async def test_complete_malformed_body_is_not_retryable() -> None:
    provider = provider_with(lambda _: httpx.Response(200, json={"unexpected": True}))

    with pytest.raises(ProviderError) as excinfo:
        await provider.complete(MESSAGES, PARAMS)

    assert excinfo.value.retryable is False


async def test_complete_transport_timeout_becomes_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(TimeoutError):
        await provider_with(handler).complete(MESSAGES, PARAMS)


async def test_complete_connection_failure_is_retryable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with pytest.raises(ProviderError) as excinfo:
        await provider_with(handler).complete(MESSAGES, PARAMS)

    assert excinfo.value.retryable is True


def _sse(*events: dict[str, object]) -> bytes:
    frames = [f"data: {json.dumps(e)}\n\n" for e in events] + ["data: [DONE]\n\n"]
    return "".join(frames).encode()


async def test_stream_yields_deltas_then_reported_usage() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        body = _sse(
            {"choices": [{"delta": {"role": "assistant"}}]},
            {"choices": [{"delta": {"content": "Hel"}}]},
            {"choices": [{"delta": {"content": "lo"}}]},
            {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 2}},
        )
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    chunks = [c async for c in provider_with(handler).stream(MESSAGES, PARAMS)]

    assert [c.text for c in chunks if c.text] == ["Hel", "lo"]
    final = chunks[-1].tokens
    assert final is not None
    assert (final.prompt_tokens, final.completion_tokens, final.estimated) == (9, 2, False)
    sent = json.loads(seen[0].content)
    assert sent["stream"] is True
    assert sent["stream_options"] == {"include_usage": True}


async def test_stream_without_usage_chunk_estimates_tokens() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, content=_sse({"choices": [{"delta": {"content": "Hi"}}]}))

    chunks = [c async for c in provider_with(handler).stream(MESSAGES, PARAMS)]

    final = chunks[-1].tokens
    assert final is not None
    assert final.estimated is True


async def test_stream_error_status_raises_before_any_chunk() -> None:
    provider = provider_with(lambda _: httpx.Response(503, text="overloaded"))

    with pytest.raises(ProviderError) as excinfo:
        async for _ in provider.stream(MESSAGES, PARAMS):
            pass

    assert excinfo.value.retryable is True


@pytest.mark.parametrize(("status", "expected"), [(200, True), (500, False)])
async def test_ready_reflects_models_endpoint(status: int, expected: bool) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/models"
        return httpx.Response(status, json={"data": []})

    assert await provider_with(handler).ready() is expected


async def test_ready_is_false_when_server_unreachable() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    assert await provider_with(handler).ready() is False
