"""The written cases that measure spec rule 18 are only evidence if they are
well formed: each pattern really is what it says, and tuning never touches the
held-out problems."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apollo.overseer.transcript_coverage import _REASONING_CREDIT_INSTRUCTION
from apollo.smart_questions.selection import is_graded
from campaign.reasoning_replay import ReplayCase, load_cases

pytestmark = pytest.mark.unit

_DIRECTORY = Path(__file__).resolve().parents[1] / "fixtures" / "reasoning_rule"
_CASES = load_cases([_DIRECTORY])
_BY_NAME = {case.name: case for case in _CASES}
_RIGHT_RESULT = {
    "bernoulli_principle": "194000",
    "nominal_vs_real_gdp": "2859.5",
    "ratio_root_tests": "convergent",
    "numerical_integration": "2.75",
    "gdp_components": "560",
    "alternating_series": "conditionally convergent",
}
_NUMBER = re.compile(r"\d+(?:\.\d+)?")
_WORKING = re.compile(r"[=+*/^×÷]|\b(because|since|so|divid\w*|multipl\w*|minus|plus|times)\b")


def _split(split: str) -> list[ReplayCase]:
    return [case for case in _CASES if case.split == split]


def _student(case: ReplayCase) -> list[str]:
    return [content for role, content in case.transcript if role == "student"]


def _numberless(case: ReplayCase) -> list[tuple[str, str]]:
    return [(role, _NUMBER.sub("#", content)) for role, content in case.transcript]


def test_every_case_loads_and_has_a_role() -> None:
    assert len(_CASES) == 23
    assert len(_split("tune")) == 12
    assert len(_split("held_out")) == 11
    assert all(case.kind == "written" and case.pattern for case in _CASES)


def test_tune_and_held_out_share_no_problem() -> None:
    tune = {case.problem.id for case in _split("tune")}
    held_out = {case.problem.id for case in _split("held_out")}

    assert len(tune) == len(held_out) == 3
    assert not tune & held_out


def test_tune_split_exercises_every_clause() -> None:
    tune = _split("tune")

    assert {case.pattern for case in tune} == {
        "wrong_number",
        "right_number",
        "bare_right",
        "wrong_method",
        "terse",
    }
    assert any(
        case.pattern == "bare_right" and not re.search(r"\d", " ".join(_student(case)))
        for case in tune
    )
    assert {"wrong_number", "bare_right"} <= {case.pattern for case in tune if case.ledger}
    assert all(case.wrong_ideas for case in _CASES if case.pattern == "wrong_method")


def test_every_wrong_number_case_has_a_twin_that_differs_only_in_numbers() -> None:
    wrong = [case for case in _CASES if case.pattern == "wrong_number"]

    assert wrong
    for case in wrong:
        assert case.twin is not None, case.name
        twin = _BY_NAME[case.twin]
        assert case.transcript != twin.transcript, case.name
        assert _numberless(case) == _numberless(twin), case.name
        assert (case.ledger is None) == (twin.ledger is None), case.name
        assert [row["reference_node_id"] for row in case.ledger or ()] == [
            row["reference_node_id"] for row in twin.ledger or ()
        ], case.name


def test_bare_right_cases_contain_the_right_result_and_no_working() -> None:
    bare = [case for case in _CASES if case.pattern == "bare_right"]

    assert {case.problem.concept_id for case in bare} == set(_RIGHT_RESULT)
    for case in bare:
        result = _RIGHT_RESULT[case.problem.concept_id]
        said = " ".join(_student(case)).lower()
        assert result in said, case.name
        assert set(_NUMBER.findall(said)) <= {result}, case.name
        assert not _WORKING.search(said), case.name
        assert len(said.split()) <= 30, case.name


def test_ledgers_cover_every_graded_idea_and_quote_the_student_verbatim() -> None:
    with_ledger = [case for case in _CASES if case.ledger is not None]

    assert len(with_ledger) == 6
    for case in with_ledger:
        graph = case.problem.to_kg_graph(attempt_id=-1)
        graded = sorted(node.node_id for node in graph.nodes if is_graded(node))
        rows = case.ledger or ()
        assert sorted(row["reference_node_id"] for row in rows) == graded, case.name
        for row in rows:
            assert bool(row["evidence"]) == (row["state"] != "missing"), case.name
            for evidence in row["evidence"]:
                role, content = case.transcript[evidence["turn_id"]]
                assert role == "student", case.name
                assert evidence["quote"] in content, case.name


def test_no_case_text_appears_in_the_prompt_block() -> None:
    """A case the block already quotes would measure memory, not the rule."""

    def runs(text: str) -> set[tuple[str, ...]]:
        words = re.findall(r"[a-z0-9']+", text.lower())
        return {tuple(words[i : i + 5]) for i in range(len(words) - 4)}

    block = _REASONING_CREDIT_INSTRUCTION.lower()
    block_runs = runs(block)
    for case in _CASES:
        for _, content in case.transcript:
            assert not runs(content) & block_runs, case.name
        # A short answer has no five-word run, so look for it whole.
        for content in _student(case):
            assert content.lower().rstrip(".?!") not in block, case.name
        assert "momentum" not in str(case.transcript).lower(), case.name
