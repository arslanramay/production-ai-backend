"""A deterministic, offline provider so the service runs and tests without keys or network."""

import asyncio
import re
from collections.abc import AsyncGenerator, Sequence

from app.providers.base import (
    Completion,
    GenerationParams,
    Message,
    StreamChunk,
    TokenCounts,
    estimate_tokens,
)

# Keyword -> canned answer. Small on purpose: it gives the eval harness something
# real to score (right answers, a fallback, an excluded phrase) without a model.
_ANSWERS: tuple[tuple[tuple[str, ...], str], ...] = (
    (
        ("idempotency", "idempotent"),
        "An idempotency key lets a client retry a request safely: the server stores the "
        "first response and returns it again instead of running the request twice.",
    ),
    (
        ("rate limit", "rate-limit", "throttl"),
        "A rate limit caps how many requests a client can make in a time window. This "
        "service uses a token bucket per API key and answers 429 with Retry-After when "
        "the bucket is empty.",
    ),
    (
        ("server-sent events", "sse", "stream"),
        "Server-Sent Events keep one HTTP response open and push text events down it, "
        "which suits token-by-token output from a model.",
    ),
    (
        ("capital of france",),
        "The capital of France is Paris.",
    ),
    (
        ("backoff", "retry", "retries"),
        "Retry transient failures with exponential backoff and jitter, so many clients "
        "that failed together do not all retry at the same moment.",
    ),
)
FALLBACK_ANSWER = "I don't know. The fake provider only answers a few fixed questions."


def answer_for(prompt: str) -> str:
    """Pick the canned answer for a prompt, or the fallback when nothing matches."""
    lowered = prompt.lower()
    for keywords, answer in _ANSWERS:
        # Match at a word start so "sse" does not fire inside "process".
        if any(re.search(rf"\b{re.escape(keyword)}", lowered) for keyword in keywords):
            return answer
    return FALLBACK_ANSWER


class FakeProvider:
    """Answers from a fixed table and streams the answer one word at a time."""

    name = "fake"

    def __init__(self, token_delay_seconds: float = 0.0) -> None:
        self._token_delay = token_delay_seconds

    def _answer(
        self, messages: Sequence[Message], max_tokens: int
    ) -> tuple[str, TokenCounts, bool]:
        last_user = next((m.content for m in reversed(messages) if m.role == "user"), "")
        words = answer_for(last_user).split(" ")
        # Each word counts as one token here; stopping at max_tokens mirrors a real model
        # cutting off with finish_reason "length".
        truncated = len(words) > max_tokens
        text = " ".join(words[:max_tokens])
        tokens = TokenCounts(
            prompt_tokens=sum(estimate_tokens(m.content) for m in messages),
            completion_tokens=estimate_tokens(text),
            estimated=True,
        )
        return text, tokens, truncated

    async def complete(self, messages: Sequence[Message], params: GenerationParams) -> Completion:
        text, tokens, truncated = self._answer(messages, params.max_tokens)
        return Completion(text=text, tokens=tokens, finish_reason="length" if truncated else "stop")

    async def stream(
        self, messages: Sequence[Message], params: GenerationParams
    ) -> AsyncGenerator[StreamChunk, None]:
        text, tokens, _ = self._answer(messages, params.max_tokens)
        for index, word in enumerate(text.split(" ")):
            if self._token_delay:
                await asyncio.sleep(self._token_delay)
            yield StreamChunk(text=word if index == 0 else f" {word}")
        yield StreamChunk(tokens=tokens)

    async def ready(self) -> bool:
        return True

    async def aclose(self) -> None:
        return None
