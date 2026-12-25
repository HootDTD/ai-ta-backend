"""The code guards of the "grade on reasoning" switch (spec rule 18): no quoted
reasoning means no credit, and the grader is never shown a worked-out number."""

from __future__ import annotations

import json
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apollo.errors import CoverageGradingError
from apollo.ontology import KGGraph, build_node
from apollo.overseer.transcript_coverage import compute_transcript_coverage_with_spans

pytestmark = pytest.mark.unit

_PROBLEM = SimpleNamespace(problem_text="Cut 0 to 2 into 4 slices.", given_values={"n": 4.0})
_SAID = "h = (b - a)/n, and T = 2.875 in the end."
_TRANSCRIPT = [("apollo", "Did you get 2.875?"), ("student", _SAID)]
_GATE = "apollo_reasoning_quotes"
_TALLY = [{"node_id": "p1", "state": "conflicting", "times_asked": 1, "student_quote": "T = 2.875"}]


def _graph() -> KGGraph:
    return KGGraph(
        nodes=[
            build_node(
                node_type="procedure_step",
                node_id=node_id,
                attempt_id=1,
                source="reference",
                content={"action": "Find h = 0.5", "purpose": ""},
            )
            for node_id in ("p1", "p2")
        ]
    )


def _reply(payload: Any) -> SimpleNamespace:
    content = payload if isinstance(payload, str) else json.dumps(payload)
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _client(span: str = "x", *, gate: tuple[Any, ...] = ({"quotes": ["h = (b - a)/n"]},)) -> Any:
    """Answers the reasoning gate from ``gate`` in turn and the grader with full credit."""
    answers = list(gate)
    verdicts = [
        {
            "node_id": node_id,
            "covered": True,
            "credit": 1.0,
            "confidence": 0.9,
            "evidence_span": span,
            "prompted": False,
            "corrected_later": False,
            "basis": "stated",
        }
        for node_id in ("p1", "p2")
    ]

    def create(**kwargs: Any) -> SimpleNamespace:
        if kwargs["response_format"]["json_schema"]["name"] != _GATE:
            return _reply({"verdicts": verdicts})
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return _reply(answer)

    client = MagicMock()
    client.chat.completions.create.side_effect = create
    return client


async def _grade(client: Any, reasoning_rule: bool = True, **kwargs: Any) -> Any:
    with patch("apollo.overseer.transcript_coverage.bounded_client", return_value=client):
        return await compute_transcript_coverage_with_spans(
            _TRANSCRIPT, _graph(), _PROBLEM, reasoning_rule=reasoning_rule, **kwargs
        )


def _calls(client: Any) -> list[tuple[str, str, str]]:
    """(schema name, system prompt, user message) of every call, in order."""
    return [
        (
            call.kwargs["response_format"]["json_schema"]["name"],
            call.kwargs["messages"][0]["content"],
            call.kwargs["messages"][1]["content"],
        )
        for call in client.chat.completions.create.call_args_list
    ]


@pytest.mark.parametrize(
    "quotes",
    [[], [""], ["because the slices are trapezoids"], ["Did you get #?"], ["T = 2.875"]],
    ids=["none", "blank", "invented", "apollo_said_it", "not_as_shown"],
)
async def test_no_quote_of_the_students_own_reasoning_means_no_credit_for_any_idea(
    quotes: list[str],
) -> None:
    client = _client(gate=({"quotes": quotes},))

    coverage, spans = await _grade(client)

    assert coverage["procedure_scores"] == {"p1": 0.0, "p2": 0.0}
    assert set(coverage["per_step"].values()) == {"missing"}
    assert coverage["basis"] == {"p1": "absent", "p2": "absent"}
    assert spans == {}
    assert [name for name, _s, _u in _calls(client)] == [_GATE]


async def test_quoted_reasoning_is_graded_as_usual() -> None:
    client = _client(gate=({"quotes": ["h  =  (b - a)/n,"]},))

    coverage, _spans = await _grade(client)

    assert coverage["procedure_scores"] == {"p1": 1.0, "p2": 1.0}
    assert [name for name, _s, _u in _calls(client)] == [_GATE, "apollo_transcript_coverage"]


async def test_the_gate_is_shown_the_hidden_number_dialogue_and_no_rubric() -> None:
    client = _client()

    await _grade(client)

    _name, _system, user = _calls(client)[0]
    assert "Cut 0 to 2 into 4 slices." in user
    assert "apollo: Did you get #?" in user
    assert "student: h = (b - a)/n, and T = # in the end." in user
    assert "Find h" not in user and "RUBRIC" not in user


async def test_the_grader_is_shown_no_worked_out_number_anywhere_the_student_wrote_one() -> None:
    client = _client()

    await _grade(client, tally_context=_TALLY, wrongness_candidates={"p1": "T = 2.875"})

    _name, _system, user = _calls(client)[1]
    assert "2.875" not in user
    assert "Find h = 0.5" in user
    assert "student: h = (b - a)/n, and T = # in the end." in user
    # "conflicting" is the live tutor's verdict on a number, so it is not passed on.
    assert '"state": "tentative"' in user and "conflicting" not in user


async def test_a_quoted_span_comes_back_in_the_students_own_words() -> None:
    _coverage, spans = await _grade(_client("T = # in the end."))

    assert spans == {"p1": "T = 2.875 in the end.", "p2": "T = 2.875 in the end."}


async def test_switch_off_asks_no_gate_and_hides_nothing() -> None:
    client = _client()

    await _grade(client, reasoning_rule=False, tally_context=_TALLY)

    [(name, _system, user)] = _calls(client)
    assert name == "apollo_transcript_coverage"
    assert f"student: {_SAID}" in user and "conflicting" in user and "#" not in user


async def test_a_gate_failure_is_retried_once() -> None:
    client = _client(gate=("not json", {"quotes": ["h = (b - a)/n"]}))

    coverage, _spans = await _grade(client)

    assert coverage["procedure_scores"] == {"p1": 1.0, "p2": 1.0}


async def test_a_gate_that_keeps_failing_is_a_grading_error_never_a_zero() -> None:
    client = _client(gate=(TimeoutError(), TimeoutError()))

    with pytest.raises(CoverageGradingError) as raised:
        await _grade(client)

    assert raised.value.stage == "transcript_adjudication"
    assert len(_calls(client)) == 2
