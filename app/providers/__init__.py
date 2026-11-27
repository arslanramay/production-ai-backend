"""Model providers and the factory that picks one from settings."""

from app.config import Settings
from app.providers.base import Provider
from app.providers.fake import FakeProvider
from app.providers.openai_compat import OpenAICompatibleProvider


def build_provider(settings: Settings) -> Provider:
    """Create the provider named by `PROVIDER`."""
    if settings.provider == "openai_compat":
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        return OpenAICompatibleProvider(
            base_url=settings.openai_base_url,
            api_key=key,
            timeout_seconds=settings.provider_timeout_seconds,
        )
    return FakeProvider(token_delay_seconds=settings.fake_token_delay_seconds)
