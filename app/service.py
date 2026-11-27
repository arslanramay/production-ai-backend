"""Chat use case: builds the prompt, calls the provider safely, and accounts for usage."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncGenerator, AsyncIterator
from typing import Any

from app.config import Settings
from app.errors import AppError
from app.prompts import Prompt
from app.providers.base import (
    Completion,
    GenerationParams,
    Message,
    Provider,
    ProviderError,
    StreamChunk,
    TokenCounts,
    estimate_tokens,
)
from app.providers.resilience import RetryPolicy, call_with_retries
from app.schemas import ChatRequest, ChatResponse
from app.security import Caller
from app.usage import UsageRecord, cost_usd, record_usage

logger = logging.getLogger(__name__)

_NO_TOKENS = TokenCounts(prompt_tokens=0, completion_tokens=0, estimated=True)


def provider_failure(exc: TimeoutError | ProviderError) -> AppError:
    """Translate a provider failure into the error the client sees."""
    if isinstance(exc, TimeoutError):
        return AppError(504, "provider_timeout", "The model provider did not answer in time.")
    if exc.retryable:
        return AppError(503, "provider_unavailable", "The model provider is unavailable.")
    return AppError(502, "provider_error", "The model provider rejected the request.")


def sse(event: str, data: dict[str, Any]) -> str:
    """Format one Server-Sent Event frame."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


class ChatService:
    def __init__(
        self, provider: Provider, settings: Settings, prompt: Prompt, policy: RetryPolicy
    ) -> None:
        self._provider = provider
        self._settings = settings
        self._prompt = prompt
        self._policy = policy

    def _prepare(self, request: ChatRequest) -> tuple[list[Message], GenerationParams]:
        # The system prompt goes in its own message, and user text stays in user
        # messages, so user content is never spliced into the instructions.
        messages = [Message(role="system", content=self._prompt.text)]
        messages += [Message(role=m.role, content=m.content) for m in request.messages]

        input_tokens = sum(estimate_tokens(m.content) for m in messages)
        if input_tokens > self._settings.max_input_tokens:
            raise AppError(
                422,
                "input_too_long",
                f"The conversation is about {input_tokens} tokens; the limit is "
                f"{self._settings.max_input_tokens}. Send fewer or shorter messages.",
            )

        max_tokens = min(
            request.max_tokens or self._settings.max_output_tokens,
            self._settings.max_output_tokens,
        )
        params = GenerationParams(
            model=self._settings.model,
            max_tokens=max_tokens,
            temperature=self._settings.temperature,
        )
        return messages, params

    def _record(
        self,
        caller: Caller,
        endpoint: str,
        tokens: TokenCounts,
        started: float,
        attempts: int,
        outcome: str,
    ) -> UsageRecord:
        record = UsageRecord(
            key_id=caller.key_id,
            endpoint=endpoint,
            provider=self._provider.name,
            model=self._settings.model,
            prompt_version=self._prompt.version,
            prompt_tokens=tokens.prompt_tokens,
            completion_tokens=tokens.completion_tokens,
            estimated=tokens.estimated,
            cost_usd=str(
                cost_usd(
                    tokens,
                    self._settings.price_input_per_1k_usd,
                    self._settings.price_output_per_1k_usd,
                )
            ),
            latency_ms=round((time.perf_counter() - started) * 1000, 2),
            attempts=attempts,
            outcome=outcome,
        )
        record_usage(record)
        return record

    async def complete(self, request: ChatRequest, caller: Caller) -> ChatResponse:
        """Answer a chat request in one response.

        Raises:
            AppError: input too long, or the provider failed after retries.
        """
        messages, params = self._prepare(request)
        started = time.perf_counter()

        attempts = 0

        async def call() -> Completion:
            nonlocal attempts
            attempts += 1
            return await self._provider.complete(messages, params)

        try:
            outcome = await call_with_retries(call, self._policy)
        except (TimeoutError, ProviderError) as exc:
            self._record(caller, "chat", _NO_TOKENS, started, attempts, "error")
            raise provider_failure(exc) from exc

        completion = outcome.value
        record = self._record(caller, "chat", completion.tokens, started, outcome.attempts, "ok")
        return ChatResponse(
            id=f"chat_{uuid.uuid4().hex}",
            model=self._settings.model,
            content=completion.text,
            finish_reason=completion.finish_reason,
            usage=record.to_usage(),
        )

    async def open_stream(self, request: ChatRequest, caller: Caller) -> AsyncIterator[str]:
        """Start a streamed answer and return its Server-Sent Event frames.

        Retries happen only until the first chunk arrives. After that, text has reached
        the client and a retry would repeat it, so a later failure ends the stream with
        an `error` event instead.

        Raises:
            AppError: input too long, or the provider failed before sending anything.
        """
        messages, params = self._prepare(request)
        started = time.perf_counter()

        attempts = 0

        async def first_chunk() -> tuple[AsyncGenerator[StreamChunk, None], StreamChunk]:
            nonlocal attempts
            attempts += 1
            stream = self._provider.stream(messages, params)
            try:
                return stream, await anext(stream)
            except StopAsyncIteration:
                return stream, StreamChunk()
            except BaseException:
                await stream.aclose()
                raise

        try:
            outcome = await call_with_retries(first_chunk, self._policy)
        except (TimeoutError, ProviderError) as exc:
            self._record(caller, "chat_stream", _NO_TOKENS, started, attempts, "error")
            raise provider_failure(exc) from exc

        stream, first = outcome.value
        return self._events(stream, first, messages, caller, started, outcome.attempts)

    async def _events(
        self,
        stream: AsyncGenerator[StreamChunk, None],
        chunk: StreamChunk,
        messages: list[Message],
        caller: Caller,
        started: float,
        attempts: int,
    ) -> AsyncIterator[str]:
        response_id = f"chat_{uuid.uuid4().hex}"
        produced: list[str] = []
        tokens: TokenCounts | None = None
        # Stays "cancelled" if the client disconnects and the generator is closed early.
        result = "cancelled"
        try:
            while True:
                if chunk.tokens is not None:
                    tokens = chunk.tokens
                if chunk.text:
                    produced.append(chunk.text)
                    yield sse("token", {"text": chunk.text})
                try:
                    async with asyncio.timeout(self._policy.timeout):
                        chunk = await anext(stream)
                except StopAsyncIteration:
                    break
            result = "ok"
        except (TimeoutError, ProviderError) as exc:
            result = "interrupted"
            logger.warning("stream_interrupted", extra={"error": type(exc).__name__})
            error = provider_failure(exc)
            yield sse("error", {"code": error.code, "message": error.message})
        finally:
            await stream.aclose()
            if tokens is None:
                # The stream ended before the provider reported usage; bill what we saw.
                tokens = TokenCounts(
                    prompt_tokens=sum(estimate_tokens(m.content) for m in messages),
                    completion_tokens=estimate_tokens("".join(produced)),
                    estimated=True,
                )
            record = self._record(caller, "chat_stream", tokens, started, attempts, result)

        if result == "ok":
            yield sse(
                "done",
                {
                    "id": response_id,
                    "model": self._settings.model,
                    "usage": record.to_usage().model_dump(),
                },
            )
