"""FastAPI dependencies. Shared objects live on `app.state`, built once in `create_app`."""

from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends, Header, Request

from app.idempotency import IdempotencyStore
from app.providers.base import Provider
from app.rate_limit import RateLimiter
from app.security import ApiKeyAuthenticator, Caller
from app.service import ChatService


@dataclass(frozen=True)
class Services:
    """Everything a request may need, typed (unlike `app.state`, which is `Any`)."""

    authenticator: ApiKeyAuthenticator
    rate_limiter: RateLimiter
    idempotency: IdempotencyStore
    chat: ChatService
    provider: Provider


def get_services(request: Request) -> Services:
    services: Services = request.app.state.services
    return services


ServicesDep = Annotated[Services, Depends(get_services)]


def require_caller(
    services: ServicesDep,
    authorization: Annotated[str | None, Header()] = None,
) -> Caller:
    """Authenticate, then rate-limit by key. Auth runs first so anonymous traffic
    cannot drain a real key's bucket."""
    caller = services.authenticator.authenticate(authorization)
    services.rate_limiter.check(caller.key_id)
    return caller


CallerDep = Annotated[Caller, Depends(require_caller)]
