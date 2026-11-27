"""Adapter for any server that speaks the OpenAI Chat Completions API.

That covers Ollama (`http://localhost:11434/v1`), vLLM, LM Studio, LiteLLM and OpenAI
itself. It uses httpx directly instead of a vendor SDK so the same code talks to all of
them and tests can swap in `httpx.MockTransport`.
"""

import json
from collections.abc import AsyncGenerator, Sequence
from typing import Any

import httpx

from app.providers.base import (
    Completion,
    GenerationParams,
    Message,
    ProviderError,
    StreamChunk,
    TokenCounts,
    estimate_tokens,
)

# Status codes worth retrying: rate limited, or the server (or a proxy) failed.
RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})


class OpenAICompatibleProvider:
    """Calls `POST {base_url}/chat/completions`, streaming or not."""

    name = "openai_compat"

    def __init__(
        self,
        base_url: str,
        api_key: str | None = None,
        timeout_seconds: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers=headers,
            timeout=timeout_seconds,
            transport=transport,
        )

    @staticmethod
    def _body(
        messages: Sequence[Message], params: GenerationParams, *, stream: bool
    ) -> dict[str, Any]:
        body: dict[str, Any] = {
            "model": params.model,
            "messages": [{"role": m.role, "content": m.content} for m in messages],
            "max_tokens": params.max_tokens,
            "temperature": params.temperature,
            "stream": stream,
        }
        if stream:
            # Asks the server for a final usage chunk; servers that ignore it fall back
            # to the local estimate below.
            body["stream_options"] = {"include_usage": True}
        return body

    @staticmethod
    def _raise_for_status(response: httpx.Response) -> None:
        if response.is_success:
            return
        raise ProviderError(
            f"provider returned HTTP {response.status_code}",
            retryable=response.status_code in RETRYABLE_STATUS,
            status_code=response.status_code,
        )

    async def complete(self, messages: Sequence[Message], params: GenerationParams) -> Completion:
        try:
            response = await self._client.post(
                "chat/completions", json=self._body(messages, params, stream=False)
            )
        except httpx.TimeoutException as exc:
            raise TimeoutError("provider request timed out") from exc
        except httpx.TransportError as exc:
            raise ProviderError(
                f"provider unreachable: {type(exc).__name__}", retryable=True
            ) from exc
        self._raise_for_status(response)

        try:
            data = response.json()
            choice = data["choices"][0]
            text = choice["message"]["content"] or ""
            finish = choice.get("finish_reason") or "stop"
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProviderError("provider returned an unexpected body", retryable=False) from exc

        return Completion(
            text=text, tokens=_tokens(data.get("usage"), messages, text), finish_reason=finish
        )

    async def stream(
        self, messages: Sequence[Message], params: GenerationParams
    ) -> AsyncGenerator[StreamChunk, None]:
        body = self._body(messages, params, stream=True)
        produced: list[str] = []
        usage: dict[str, Any] | None = None
        try:
            async with self._client.stream("POST", "chat/completions", json=body) as response:
                if not response.is_success:
                    await response.aread()
                    self._raise_for_status(response)
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line.removeprefix("data:").strip()
                    if payload == "[DONE]":
                        break
                    try:
                        event = json.loads(payload)
                    except json.JSONDecodeError as exc:
                        raise ProviderError(
                            "provider sent malformed stream data", retryable=False
                        ) from exc
                    usage = event.get("usage") or usage
                    for choice in event.get("choices") or []:
                        piece = (choice.get("delta") or {}).get("content")
                        if piece:
                            produced.append(piece)
                            yield StreamChunk(text=piece)
        except httpx.TimeoutException as exc:
            raise TimeoutError("provider stream timed out") from exc
        except httpx.TransportError as exc:
            raise ProviderError(
                f"provider unreachable: {type(exc).__name__}", retryable=True
            ) from exc
        yield StreamChunk(tokens=_tokens(usage, messages, "".join(produced)))

    async def ready(self) -> bool:
        try:
            response = await self._client.get("models", timeout=2.0)
        except httpx.HTTPError:
            return False
        return response.is_success

    async def aclose(self) -> None:
        await self._client.aclose()


def _tokens(usage: Any, messages: Sequence[Message], text: str) -> TokenCounts:
    if isinstance(usage, dict) and "prompt_tokens" in usage and "completion_tokens" in usage:
        return TokenCounts(
            prompt_tokens=int(usage["prompt_tokens"]),
            completion_tokens=int(usage["completion_tokens"]),
            estimated=False,
        )
    return TokenCounts(
        prompt_tokens=sum(estimate_tokens(m.content) for m in messages),
        completion_tokens=estimate_tokens(text),
        estimated=True,
    )
