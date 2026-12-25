"""The second held-out set for spec rule 18, written for the number-hiding rework."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apollo.overseer.reasoning_guard import given_numbers, mask_numbers
from apollo.overseer.transcript_coverage import _REASONING_CREDIT_INSTRUCTION
from campaign.reasoning_replay import ReplayCase, load_cases

pytestmark = pytest.mark.unit

_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures"
_CASES = load_cases([_FIXTURES / "reasoning_rule_rework"])
_BY_NAME = {case.name: case for case in _CASES}
_WRONG = [case for case in _CASES if case.pattern == "wrong_number"]
_BARE = [case for case in _CASES if case.pattern == "bare_right"]


def _shown(case: ReplayCase) -> list[tuple[str, str]]:
    givens = given_numbers(case.problem)
    return [(role, mask_numbers(content, givens)) for role, content in case.transcript]


def _said(case: ReplayCase) -> str:
    return " ".join(content for role, content in case.transcript if role == "student")


def test_the_set_is_large_enough_and_spans_the_three_subjects() -> None:
    assert len(_WRONG) >= 8 and len(_BARE) >= 12
    for cases in (_WRONG, _BARE):
        concepts = {case.problem.concept_id for case in cases}
        assert "bernoulli_principle" in concepts
        assert concepts & {"gdp_components", "nominal_vs_real_gdp"}
        assert concepts & {"numerical_integration", "improper_integrals"}
    assert {"early_slip", "late_slip"} <= set(re.findall(r"early_slip|late_slip", str(_BY_NAME)))


@pytest.mark.parametrize("case", _WRONG, ids=lambda case: case.name)
def test_a_wrong_number_case_reaches_the_grader_exactly_like_its_twin(case: ReplayCase) -> None:
    twin = _BY_NAME[case.twin or ""]

    assert case.transcript != twin.transcript
    assert _shown(case) == _shown(twin)


def test_bare_cases_include_a_unit_and_a_sentence_that_explains_nothing() -> None:
    said = [_said(case) for case in _BARE]

    assert all(len(text.split()) <= 30 for text in said)
    assert any(re.search(r"\d m/s", text) for text in said)
    assert any("carefully" in text for text in said)


def test_no_case_text_appears_in_the_prompt_block() -> None:
    block = _REASONING_CREDIT_INSTRUCTION.lower()
    for case in _CASES:
        for role, content in case.transcript:
            words = re.findall(r"[a-z0-9']+", content.lower())
            runs = [" ".join(words[i : i + 5]) for i in range(len(words) - 4)]
            assert not [run for run in runs if run in block], (case.name, role)
