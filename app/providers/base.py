"""The contract every model provider implements, and the errors it may raise."""

import math
from collections.abc import AsyncGenerator, Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

Role = Literal["system", "user", "assistant"]


@dataclass(frozen=True)
class Message:
    role: Role
    content: str


@dataclass(frozen=True)
class GenerationParams:
    model: str
    max_tokens: int
    temperature: float


@dataclass(frozen=True)
class TokenCounts:
    prompt_tokens: int
    completion_tokens: int
    # True when the provider did not report usage and the numbers are a local estimate.
    estimated: bool


@dataclass(frozen=True)
class Completion:
    text: str
    tokens: TokenCounts
    finish_reason: str


@dataclass(frozen=True)
class StreamChunk:
    """A piece of streamed text. The final chunk carries the token counts instead."""

    text: str = ""
    tokens: TokenCounts | None = None


class ProviderError(Exception):
    """A provider call failed. `retryable` marks failures worth another attempt."""

    def __init__(self, message: str, *, retryable: bool, status_code: int | None = None) -> None:
        super().__init__(message)
        self.retryable = retryable
        self.status_code = status_code


class Provider(Protocol):
    """What the chat service needs from a model backend.

    Like an interface in TypeScript: anything with these methods fits, no base class needed.
    """

    name: str

    async def complete(self, messages: Sequence[Message], params: GenerationParams) -> Completion:
        """Return the whole answer at once."""
        ...

    def stream(
        self, messages: Sequence[Message], params: GenerationParams
    ) -> AsyncGenerator[StreamChunk, None]:
        """Yield the answer as it is generated, ending with a chunk that carries token counts."""
        ...

    async def ready(self) -> bool:
        """Report whether the backend can serve traffic right now."""
        ...

    async def aclose(self) -> None:
        """Release connections on shutdown."""
        ...


def estimate_tokens(text: str) -> int:
    """Rough token count (about four characters per token for English).

    Good enough for limits and cost estimates when a provider reports no usage;
    swap in the model's own tokenizer when you need exact numbers.
    """
    return max(1, math.ceil(len(text) / 4)) if text else 0
