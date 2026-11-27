"""Run the golden dataset through the chat service and score the answers.

    python -m evals.run                      # the configured provider (fake by default)
    PROVIDER=openai_compat MODEL=qwen3:8b python -m evals.run --min-pass-rate 0.8

Checks are deterministic (must include, must exclude, length) so the same run gives the
same score. Model-graded checks belong in a second stage once these pass.
"""

import argparse
import asyncio
import json
import sys
from dataclasses import dataclass, field
from pathlib import Path

from app.config import Settings, get_settings
from app.prompts import load_prompt
from app.providers import build_provider
from app.providers.resilience import RetryPolicy
from app.schemas import ChatMessage, ChatRequest
from app.security import Caller
from app.service import ChatService

DEFAULT_DATASET = Path(__file__).with_name("golden.jsonl")
# Usage records from eval runs are logged under this ID, so their cost is easy to separate.
EVAL_CALLER = Caller(key_id="eval")


@dataclass(frozen=True)
class Case:
    id: str
    prompt: str
    must_include: list[str] = field(default_factory=list)
    must_exclude: list[str] = field(default_factory=list)
    max_words: int | None = None


@dataclass(frozen=True)
class CaseResult:
    case_id: str
    answer: str
    failures: list[str]

    @property
    def passed(self) -> bool:
        return not self.failures


@dataclass(frozen=True)
class Report:
    results: list[CaseResult]

    @property
    def pass_rate(self) -> float:
        return sum(r.passed for r in self.results) / len(self.results) if self.results else 0.0


def load_cases(path: Path) -> list[Case]:
    """Read one JSON object per line; blank lines are skipped."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [Case(**json.loads(line)) for line in lines if line.strip()]


def score(case: Case, answer: str) -> list[str]:
    """Return the reasons an answer fails its case (empty when it passes)."""
    lowered = answer.lower()
    failures = [f"missing {s!r}" for s in case.must_include if s.lower() not in lowered]
    failures += [f"contains {s!r}" for s in case.must_exclude if s.lower() in lowered]
    words = len(answer.split())
    if case.max_words is not None and words > case.max_words:
        failures.append(f"{words} words, limit {case.max_words}")
    return failures


async def run_evals(service: ChatService, cases: list[Case]) -> Report:
    """Answer every case through the real service path (prompt, limits, retries)."""
    results = []
    for case in cases:
        request = ChatRequest(messages=[ChatMessage(role="user", content=case.prompt)])
        response = await service.complete(request, EVAL_CALLER)
        results.append(CaseResult(case.id, response.content, score(case, response.content)))
    return Report(results)


def build_service(settings: Settings) -> ChatService:
    policy = RetryPolicy(
        max_retries=settings.provider_max_retries,
        base_delay=settings.retry_base_delay_seconds,
        max_delay=settings.retry_max_delay_seconds,
        timeout=settings.provider_timeout_seconds,
    )
    return ChatService(build_provider(settings), settings, load_prompt("system"), policy)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    parser.add_argument("--min-pass-rate", type=float, default=1.0)
    args = parser.parse_args(argv)

    settings = get_settings()
    report = asyncio.run(run_evals(build_service(settings), load_cases(args.dataset)))
    for result in report.results:
        status = "PASS" if result.passed else "FAIL"
        detail = "" if result.passed else "  " + "; ".join(result.failures)
        print(f"{status}  {result.case_id}{detail}")
    print(f"\nprovider={settings.provider} model={settings.model} pass_rate={report.pass_rate:.2f}")
    return 0 if report.pass_rate >= args.min_pass_rate else 1


if __name__ == "__main__":
    sys.exit(main())
