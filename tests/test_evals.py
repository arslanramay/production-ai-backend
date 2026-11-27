import pytest

from evals.run import DEFAULT_DATASET, Case, build_service, load_cases, run_evals, score
from tests.conftest import make_settings


def test_score_reports_each_failed_check() -> None:
    case = Case(id="c", prompt="p", must_include=["paris"], must_exclude=["london"], max_words=3)

    failures = score(case, "London is lovely in spring")

    assert failures == ["missing 'paris'", "contains 'london'", "5 words, limit 3"]


def test_score_passes_a_matching_answer_case_insensitively() -> None:
    case = Case(id="c", prompt="p", must_include=["Paris"], must_exclude=["london"], max_words=10)

    assert score(case, "The capital of France is PARIS.") == []


@pytest.mark.eval
async def test_golden_dataset_passes_on_fake_provider() -> None:
    cases = load_cases(DEFAULT_DATASET)

    report = await run_evals(build_service(make_settings()), cases)

    failing = {r.case_id: r.failures for r in report.results if not r.passed}
    assert failing == {}
    assert len(report.results) == len(cases)
