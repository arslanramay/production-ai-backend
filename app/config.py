"""Application settings, read once from the environment (and `.env` for local runs)."""

from decimal import Decimal
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


class Settings(BaseSettings):
    """Every tunable value lives here so nothing is hard-coded in handlers.

    Field names map to upper-case environment variables (`provider` -> `PROVIDER`).
    """

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "production-ai-backend"
    log_level: str = "INFO"
    # Inside a container the service must listen on every interface to be reachable.
    host: str = "0.0.0.0"
    port: int = 8000

    # NoDecode keeps pydantic-settings from expecting JSON, so `API_KEYS=a,b` works.
    api_keys: Annotated[list[SecretStr], NoDecode] = Field(default_factory=list)

    provider: Literal["fake", "openai_compat"] = "fake"
    model: str = "fake-1"
    openai_base_url: str = "http://localhost:11434/v1"
    openai_api_key: SecretStr | None = None
    temperature: float = Field(default=0.2, ge=0.0, le=2.0)
    max_output_tokens: int = Field(default=512, ge=1)
    max_input_tokens: int = Field(default=4000, ge=1)

    provider_timeout_seconds: float = Field(default=30.0, gt=0)
    provider_max_retries: int = Field(default=2, ge=0)
    retry_base_delay_seconds: float = Field(default=0.2, ge=0)
    retry_max_delay_seconds: float = Field(default=2.0, ge=0)

    # Prices are per 1,000 tokens in USD. They default to zero because the fake provider
    # is free; set them from your provider's current price page, never from memory.
    price_input_per_1k_usd: Decimal = Decimal("0")
    price_output_per_1k_usd: Decimal = Decimal("0")

    rate_limit_requests: int = Field(default=60, ge=1)
    rate_limit_window_seconds: float = Field(default=60.0, gt=0)
    max_body_bytes: int = Field(default=32_768, ge=1)
    idempotency_ttl_seconds: float = Field(default=86_400.0, gt=0)

    # Lets you feel streaming in a terminal; tests leave it at zero.
    fake_token_delay_seconds: float = Field(default=0.0, ge=0)

    @field_validator("api_keys", mode="before")
    @classmethod
    def _split_keys(cls, value: object) -> object:
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings, built on first use."""
    return Settings()
