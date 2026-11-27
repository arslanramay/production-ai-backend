"""Application factory. `uvicorn --factory app.main:create_app` or `python -m app`."""

import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.config import Settings, get_settings
from app.dependencies import Services
from app.errors import register_error_handlers
from app.idempotency import IdempotencyStore
from app.logs import configure_logging
from app.middleware import BodySizeLimitMiddleware, RequestContextMiddleware
from app.prompts import load_prompt
from app.providers import build_provider
from app.providers.base import Provider
from app.providers.resilience import RetryPolicy
from app.rate_limit import RateLimiter
from app.routes import chat, health
from app.security import ApiKeyAuthenticator
from app.service import ChatService

logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    provider: Provider | None = None,
    retry_policy: RetryPolicy | None = None,
    clock: Callable[[], float] | None = None,
) -> FastAPI:
    """Build the app. Tests pass their own settings, provider, retry policy and clock."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)
    provider = provider or build_provider(settings)
    policy = retry_policy or RetryPolicy(
        max_retries=settings.provider_max_retries,
        base_delay=settings.retry_base_delay_seconds,
        max_delay=settings.retry_max_delay_seconds,
        timeout=settings.provider_timeout_seconds,
    )
    clock_kwargs = {"clock": clock} if clock else {}

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        if not settings.api_keys:
            logger.warning("no_api_keys_configured", extra={"effect": "every /v1 request gets 401"})
        logger.info("startup", extra={"provider": provider.name, "model": settings.model})
        yield
        await provider.aclose()

    app = FastAPI(title=settings.app_name, version="0.1.0", lifespan=lifespan)
    app.state.services = Services(
        authenticator=ApiKeyAuthenticator(settings.api_keys),
        rate_limiter=RateLimiter(
            settings.rate_limit_requests, settings.rate_limit_window_seconds, **clock_kwargs
        ),
        idempotency=IdempotencyStore(settings.idempotency_ttl_seconds, **clock_kwargs),
        chat=ChatService(provider, settings, load_prompt("system"), policy),
        provider=provider,
    )
    register_error_handlers(app)
    # Starlette runs the last-added middleware first: request context wraps everything,
    # so even a 413 from the size limit carries a request ID and gets logged.
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(health.router)
    app.include_router(chat.router)
    return app
