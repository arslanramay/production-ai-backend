"""Idempotency keys for `POST /v1/chat`.

A client that times out cannot tell whether its request ran. Sending the same
`Idempotency-Key` again returns the stored response instead of paying for a second
model call. The rules follow the common pattern (Stripe's API is the usual reference):

| Situation                               | Result                                   |
|-----------------------------------------|------------------------------------------|
| New key                                 | Request runs; a 2xx response is stored   |
| Same key, same body, finished           | Stored response, `Idempotent-Replayed`   |
| Same key, same body, still running      | 409 `idempotency_in_progress`            |
| Same key, different body                | 422 `idempotency_key_reused`             |
| Request failed                          | Key released so the client can retry     |

Storage is in process memory, scoped per API key, with a TTL. For more than one
instance use Redis: `SET key "in-progress" NX EX <ttl>` to claim, then overwrite with
the stored response, which gives the same claim-then-complete flow across processes.
"""

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from app.errors import AppError

MAX_KEY_LENGTH = 255


@dataclass
class _Entry:
    fingerprint: str
    expires_at: float
    response: dict[str, Any] | None = None  # None while the first request is in flight


def fingerprint(body: bytes) -> str:
    """Hash the raw request body so a reused key with a different body can be detected."""
    return hashlib.sha256(body).hexdigest()


class IdempotencyStore:
    def __init__(self, ttl_seconds: float, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl_seconds
        self._clock = clock
        self._entries: dict[tuple[str, str], _Entry] = {}

    def _purge_expired(self, now: float) -> None:
        expired = [k for k, entry in self._entries.items() if entry.expires_at <= now]
        for k in expired:
            del self._entries[k]

    def begin(self, owner: str, key: str, body_fingerprint: str) -> dict[str, Any] | None:
        """Claim `key` for this request, or return the stored response for a replay.

        Raises:
            AppError: 400 for a malformed key, 409 while the first request is still
                running, 422 when the key was used with a different body.
        """
        if not key or len(key) > MAX_KEY_LENGTH or not key.isprintable():
            raise AppError(
                400,
                "invalid_idempotency_key",
                f"Idempotency-Key must be 1 to {MAX_KEY_LENGTH} printable characters.",
            )
        now = self._clock()
        self._purge_expired(now)
        entry = self._entries.get((owner, key))
        if entry is None:
            self._entries[(owner, key)] = _Entry(body_fingerprint, now + self._ttl)
            return None
        if entry.fingerprint != body_fingerprint:
            raise AppError(
                422,
                "idempotency_key_reused",
                "This Idempotency-Key was already used with a different request body.",
            )
        if entry.response is None:
            raise AppError(
                409,
                "idempotency_in_progress",
                "A request with this Idempotency-Key is still being processed.",
            )
        return entry.response

    def complete(self, owner: str, key: str, response: dict[str, Any]) -> None:
        """Store the successful response so later replays return it."""
        entry = self._entries.get((owner, key))
        if entry is not None:
            entry.response = response

    def release(self, owner: str, key: str) -> None:
        """Forget a claim whose request failed, so a retry runs for real."""
        self._entries.pop((owner, key), None)

    def stored(self, owner: str, key: str) -> dict[str, Any] | None:
        """Return the stored response, if any. Used by tests to check persisted state."""
        entry = self._entries.get((owner, key))
        return entry.response if entry else None
