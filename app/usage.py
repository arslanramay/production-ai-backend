"""Token and cost accounting, one record per request."""

import logging
from dataclasses import asdict, dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.providers.base import TokenCounts
from app.schemas import Usage

logger = logging.getLogger("app.usage")

_THOUSAND = Decimal(1000)
_MICRO_DOLLAR = Decimal("0.000001")


def cost_usd(tokens: TokenCounts, price_in_per_1k: Decimal, price_out_per_1k: Decimal) -> Decimal:
    """Price a call with exact decimals, rounded to a millionth of a dollar."""
    cost = (
        Decimal(tokens.prompt_tokens) * price_in_per_1k
        + Decimal(tokens.completion_tokens) * price_out_per_1k
    ) / _THOUSAND
    return cost.quantize(_MICRO_DOLLAR, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class UsageRecord:
    """What gets logged per request: IDs, sizes and numbers, never prompt or answer text."""

    key_id: str
    endpoint: str
    provider: str
    model: str
    prompt_version: str
    prompt_tokens: int
    completion_tokens: int
    estimated: bool
    cost_usd: str
    latency_ms: float
    attempts: int
    outcome: str

    def to_usage(self) -> Usage:
        return Usage(
            prompt_tokens=self.prompt_tokens,
            completion_tokens=self.completion_tokens,
            total_tokens=self.prompt_tokens + self.completion_tokens,
            estimated=self.estimated,
            cost_usd=self.cost_usd,
        )


def record_usage(record: UsageRecord) -> None:
    """Emit the usage record as a structured log line.

    Logs are the simplest durable sink: CloudWatch Logs Insights or any log store can sum
    cost per key from them. Swap this for a queue or a table when billing depends on it.
    """
    logger.info("usage_recorded", extra=asdict(record))
