"""Request and response models for the public API."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class ChatMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # No "system" role: the system prompt belongs to the service, and letting clients
    # send their own would let them replace it.
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=8_000)


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    messages: list[ChatMessage] = Field(min_length=1, max_length=50)
    max_tokens: int | None = Field(default=None, ge=1, le=4_096)


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated: bool = Field(
        description="True when counts are a local estimate, not provider-reported."
    )
    # A string keeps exact decimal money values; a float would round.
    cost_usd: str


class ChatResponse(BaseModel):
    id: str
    model: str
    content: str
    finish_reason: str
    usage: Usage


class HealthResponse(BaseModel):
    status: Literal["ok"]


class ReadyResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    provider: str
