"""Provider test doubles. They implement the real `Provider` protocol, and mypy checks that."""

import asyncio
from collections.abc import AsyncGenerator, Sequence

from app.providers.base import (
    Completion,
    GenerationParams,
    Message,
    Provider,
    ProviderError,
    StreamChunk,
)
from app.providers.fake import FakeProvider


class ScriptedProvider:
    """Fails with the scripted exceptions first, then answers like `FakeProvider`.

    `None` in the script means "succeed on this call". Calls are counted so tests can
    check how many times the model was really invoked.
    """

    name = "scripted"

    def __init__(
        self,
        script: Sequence[BaseException | None] = (),
        delay_seconds: float = 0.0,
        fail_mid_stream: BaseException | None = None,
        ready: bool = True,
    ) -> None:
        self._script = list(script)
        self._delay = delay_seconds
        self._fail_mid_stream = fail_mid_stream
        self._ready = ready
        self._inner = FakeProvider()
        self.calls = 0
        self.closed = False

    async def _next_step(self) -> None:
        self.calls += 1
        if self._delay:
            await asyncio.sleep(self._delay)
        step = self._script.pop(0) if self._script else None
        if step is not None:
            raise step

    async def complete(self, messages: Sequence[Message], params: GenerationParams) -> Completion:
        await self._next_step()
        return await self._inner.complete(messages, params)

    async def stream(
        self, messages: Sequence[Message], params: GenerationParams
    ) -> AsyncGenerator[StreamChunk, None]:
        await self._next_step()
        sent = 0
        async for chunk in self._inner.stream(messages, params):
            if self._fail_mid_stream is not None and sent == 2:
                raise self._fail_mid_stream
            sent += 1
            yield chunk

    async def ready(self) -> bool:
        return self._ready

    async def aclose(self) -> None:
        self.closed = True


def unavailable() -> ProviderError:
    return ProviderError("HTTP 503", retryable=True, status_code=503)


def rejected() -> ProviderError:
    return ProviderError("HTTP 400", retryable=False, status_code=400)


_: type[Provider] = ScriptedProvider
