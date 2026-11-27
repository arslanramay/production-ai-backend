"""API-key authentication."""

import hashlib
import hmac
from dataclasses import dataclass

from pydantic import SecretStr

from app.errors import AppError


@dataclass(frozen=True)
class Caller:
    """Who is calling. `key_id` is a short hash, safe to log, never the key itself."""

    key_id: str


def key_id(raw_key: str) -> str:
    """Derive a stable, non-secret identifier for a key (for logs and rate-limit buckets)."""
    return hashlib.sha256(raw_key.encode()).hexdigest()[:12]


class ApiKeyAuthenticator:
    """Checks a bearer token against the configured keys in constant time."""

    def __init__(self, keys: list[SecretStr]) -> None:
        # Comparing fixed-length digests keeps compare_digest's timing independent of
        # how long each configured key is.
        self._digests = [hashlib.sha256(k.get_secret_value().encode()).digest() for k in keys]

    def authenticate(self, authorization: str | None) -> Caller:
        """Return the caller for a valid `Authorization: Bearer <key>` header.

        Raises:
            AppError: 401 when the header is missing, malformed or the key is unknown.
        """
        scheme, _, token = (authorization or "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            raise _unauthorized("Send your API key as 'Authorization: Bearer <key>'.")

        candidate = hashlib.sha256(token.encode()).digest()
        # No early exit: every configured key is compared, so response time does not
        # reveal which key (or how many) matched.
        matched = False
        for digest in self._digests:
            matched |= hmac.compare_digest(candidate, digest)
        if not matched:
            raise _unauthorized("The API key is not valid.")
        return Caller(key_id=key_id(token))


def _unauthorized(message: str) -> AppError:
    return AppError(401, "unauthorized", message, headers={"WWW-Authenticate": "Bearer"})
