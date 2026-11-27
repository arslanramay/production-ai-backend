import json
from decimal import Decimal

import pytest

from app.providers.base import TokenCounts
from app.usage import cost_usd
from tests.conftest import AUTH, AppFactory, chat_body, client_for


def test_cost_uses_exact_decimals() -> None:
    tokens = TokenCounts(prompt_tokens=1500, completion_tokens=500, estimated=False)

    cost = cost_usd(tokens, Decimal("0.15"), Decimal("0.6"))

    assert cost == Decimal("0.525000")  # 1.5 * 0.15 + 0.5 * 0.6


def test_cost_rounds_to_a_millionth_of_a_dollar() -> None:
    tokens = TokenCounts(prompt_tokens=1, completion_tokens=0, estimated=False)

    assert cost_usd(tokens, Decimal("0.0015"), Decimal("0")) == Decimal("0.000002")


async def test_chat_response_and_log_carry_the_same_usage_record(
    app_factory: AppFactory, capsys: pytest.CaptureFixture[str]
) -> None:
    app = app_factory(price_input_per_1k_usd="0.5", price_output_per_1k_usd="1.5")
    async with client_for(app) as client:
        response = await client.post("/v1/chat", json=chat_body(), headers=AUTH)

    usage = response.json()["usage"]
    expected_cost = (
        Decimal(usage["prompt_tokens"]) * Decimal("0.5")
        + Decimal(usage["completion_tokens"]) * Decimal("1.5")
    ) / 1000
    assert Decimal(usage["cost_usd"]) == expected_cost.quantize(Decimal("0.000001"))
    assert usage["estimated"] is True

    logs = [json.loads(line) for line in capsys.readouterr().out.splitlines()]
    record = next(line for line in logs if line["event"] == "usage_recorded")
    assert record["cost_usd"] == usage["cost_usd"]
    assert record["prompt_tokens"] == usage["prompt_tokens"]
    assert record["completion_tokens"] == usage["completion_tokens"]
    assert record["endpoint"] == "chat"
    assert len(record["prompt_version"]) == 12
