"""Rule 12, the checks that call a model: the blind solve and the answer leak (contracts 8)."""

from __future__ import annotations

import copy
import json
import logging
from typing import Any

import pytest

from apollo.agent.structured_llm import StructuredLLMError
from apollo.provisioning.problem_leak_guard import check_problem_leak
from apollo.schemas.problem import Problem
from apollo.stages.authoring.checks import (
    CheckFailure,
    check_cold_solve,
    check_leak,
    check_near_copy,
    check_numbers,
)
from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.tests.test_checks_free import brief, fixture_draft, formatted
from apollo.stages.script_eval import evaluate_script
from apollo.stages.script_schema import ProblemFacts, ScriptDraft, StoredScript
from apollo.stages.tests.source_scan import REPO
from apollo.stages.tests.test_script_writer import APITimeoutError, _Client, _reply, _StatusError

_NO_LEAK = {"leaked": False, "confidence": 0.9, "quoted_span": None}


def _checked(name: str) -> tuple[dict[str, Any], ProblemFacts, StoredScript]:
    problem = formatted(fixture_draft(name))
    stored = check_numbers(problem.draft, problem.facts)
    assert isinstance(stored, StoredScript), stored
    return problem.payload, problem.facts, stored


def _symbolic() -> tuple[ProblemFacts, StoredScript]:
    fixture = json.loads(
        (REPO / "apollo/stages/tests/fixtures/scripts/calc_ibp_01.json").read_text()
    )
    facts = ProblemFacts.from_payload(json.loads((REPO / fixture["problem_file"]).read_text()))
    stored = evaluate_script(ScriptDraft.model_validate(fixture["draft"]), facts).stored
    assert stored is not None and stored.kind == "symbolic"
    return facts, stored


def _solution(
    *, value: str | None = None, unit: str | None = None, expression: str | None = None
) -> dict[str, Any]:
    return {
        "solution": "Worked steps.",
        "answer_value": value,
        "answer_unit": unit,
        "answer_expression": expression,
        "conclusion": "It diverges.",
    }


def _ideas(**present: bool) -> dict[str, Any]:
    return {"ideas": [{"id": key, "present": value} for key, value in present.items()]}


_GRADED = ("positive_terms", "lower_bound", "choose_series", "conclude")


def _all_present() -> dict[str, Any]:
    return _ideas(**dict.fromkeys(_GRADED, True))


def _cold(facts: ProblemFacts, stored: StoredScript, *replies: Any) -> CheckFailure | None:
    return check_cold_solve(facts, stored, charges=[], client=_Client(*replies))


def test_both_fixture_problems_pass_every_check() -> None:
    """The guard settles the numeric one by itself; only the prose one needs the judge."""
    replies = {
        "numeric": (_reply(_solution(value="0.03169", unit="m^3/s")),),
        "conceptual": (_reply(_solution()), _reply(_all_present()), _reply(_NO_LEAK)),
    }
    purposes = {
        "numeric": ["cold_solve"],
        "conceptual": ["cold_solve", "idea_compare", "leak_judge"],
    }
    for name, outcomes in replies.items():
        payload, facts, stored = _checked(name)
        client = _Client(*outcomes)
        charges: list[Charge] = []

        assert check_near_copy(facts.problem_text, brief()) is None
        assert check_cold_solve(facts, stored, charges=charges, client=client) is None
        assert check_leak(payload, stored, charges=charges, client=client) is None
        assert [charge.purpose for charge in charges] == purposes[name]


def test_cold_solver_sees_only_the_problem_text() -> None:
    """A solver shown the answer, the givens list or the reference proves nothing."""
    _, facts, stored = _checked("numeric")
    client = _Client(_reply(_solution(value="0.03169", unit="m^3/s")))

    check_cold_solve(facts, stored, charges=[], client=client)

    assert client.payload(0) == {"problem_text": facts.problem_text}
    assert "0.0316" not in client.sent[0]["messages"][0]["content"]


@pytest.mark.parametrize(
    ("value", "unit", "passes"),
    [
        ("0.03169", "m^3/s", True),
        ("0.0317", "m^3/s", True),
        ("31.69", "L/s", True),
        ("0.05", "m^3/s", False),
        ("0.03169", "m/s", False),
        (None, None, False),
    ],
)
def test_cold_solve_accepts_rounding_and_unit_conversion_and_rejects_a_wrong_number(
    value: str | None, unit: str | None, passes: bool
) -> None:
    _, facts, stored = _checked("numeric")

    result = _cold(facts, stored, _reply(_solution(value=value, unit=unit)))

    assert (result is None) == passes
    if result is not None:
        assert (result.check, result.repairable) == ("cold_solve", False)


@pytest.mark.parametrize(
    ("expression", "passes"),
    [
        ("x*exp(x) - exp(x) + C", True),
        ("x*exp(x)", False),
        ("the integral by parts", False),
        (None, False),
    ],
)
def test_unreadable_cold_function_fails(expression: str | None, passes: bool) -> None:
    """For a function, only a confirmed match passes: unreadable is not proof."""
    facts, stored = _symbolic()

    result = _cold(facts, stored, _reply(_solution(expression=expression)))

    assert (result is None) == passes


def test_idea_comparison_is_told_the_graded_ideas_and_the_cold_solution() -> None:
    _, facts, stored = _checked("conceptual")
    client = _Client(_reply(_solution()), _reply(_all_present()))

    check_cold_solve(facts, stored, charges=[], client=client)

    sent = client.payload(1)
    assert sorted(idea["id"] for idea in sent["ideas"]) == sorted(_GRADED)
    assert sent["solution"] == {"solution": "Worked steps.", "conclusion": "It diverges."}
    assert "contradicts" in client.sent[1]["messages"][0]["content"]


@pytest.mark.parametrize(
    "reply",
    [
        _ideas(**dict.fromkeys(_GRADED[:-1], True)),
        _ideas(**dict.fromkeys((*_GRADED, "p_series"), True)),
        _ideas(**{**dict.fromkeys(_GRADED, True), "conclude": False}),
        {"ideas": [*_all_present()["ideas"], {"id": "conclude", "present": True}]},
    ],
    ids=["missing", "extra", "absent", "repeated"],
)
def test_missing_or_extra_idea_fails(reply: dict[str, Any]) -> None:
    _, facts, stored = _checked("conceptual")

    result = _cold(facts, stored, _reply(_solution()), _reply(reply))

    assert result is not None and result.check == "cold_solve"


def test_a_conceptual_problem_with_no_graded_idea_cannot_pass() -> None:
    _, facts, stored = _checked("conceptual")
    ungraded = ProblemFacts(facts.problem_text, {}, facts.target_unknown, steps=())

    result = _cold(ungraded, stored, _reply(_solution()))

    assert result is not None and result.check == "cold_solve"


@pytest.mark.parametrize(
    "error", [APITimeoutError(), ConnectionError("reset"), _StatusError(429), _StatusError(400)]
)
def test_outage_propagates_from_the_cold_solve(error: Exception) -> None:
    """An outage says nothing about the problem, so it is not a discard."""
    for name, before in (("numeric", ()), ("conceptual", (_reply(_solution()),))):
        _, facts, stored = _checked(name)
        charges: list[Charge] = []

        with pytest.raises(StructuredLLMError):
            check_cold_solve(facts, stored, charges=charges, client=_Client(*before, error))

        assert len(charges) == len(before) + 1


@pytest.mark.parametrize(
    "reply",
    [
        _reply(_solution(), finish_reason="length"),
        _reply(_solution(), refusal="no"),
        _reply("not json"),
        _reply({"solution": "x"}),
    ],
    ids=["truncated", "refusal", "invalid_json", "schema_mismatch"],
)
def test_an_unusable_cold_solve_reply_fails_the_check(reply: Any) -> None:
    _, facts, stored = _checked("numeric")

    result = _cold(facts, stored, reply)

    assert result is not None and result.check == "cold_solve"


@pytest.mark.parametrize(
    "outcome",
    [
        _StatusError(400),
        APITimeoutError(),
        _reply("not json"),
        _reply({"leaked": True, "confidence": 0.9, "quoted_span": "diverges"}),
        _reply({"leaked": False, "confidence": 0.0, "quoted_span": None}),
    ],
    ids=["rejected", "timeout", "unreadable", "leaked", "no confidence"],
)
def test_leak_judge_failure_is_a_discard(outcome: Any, caplog: pytest.LogCaptureFixture) -> None:
    """``check_problem_leak`` calls a failed judge clean; the pipeline must not."""
    payload, facts, stored = _checked("conceptual")

    with caplog.at_level(logging.INFO, logger="apollo.stages.authoring.checks"):
        result = check_leak(payload, stored, charges=[], client=_Client(outcome))

    assert result is not None and (result.check, result.repairable) == ("leak", False)
    assert facts.problem_text not in result.reason
    assert "check=leak result=fail" in caplog.text


def test_the_judge_is_sent_no_temperature_and_no_number_bounds() -> None:
    """gpt-6 rejects temperature 0, and the bounds were never tried on it."""
    payload, _, stored = _checked("conceptual")
    client = _Client(_reply(_NO_LEAK))

    check_leak(payload, stored, charges=[], client=client)

    (sent,) = client.sent
    assert "temperature" not in sent
    schema = sent["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["confidence"] == {"type": "number"}
    assert client.payload(0)["problem_text"] == payload["problem_text"]


def test_leak_judge_without_the_adapter_would_pass() -> None:
    """Why the adapter exists: the guard swallows the rejection and says not leaked."""
    payload, _, _ = _checked("conceptual")

    def rejects_temperature(**call: Any) -> str:
        assert call["temperature"] == 0.0
        raise _StatusError(400)

    verdict = check_problem_leak(Problem.model_validate(payload), chat_fn=rejects_temperature)

    assert not verdict.leaked


def test_failed_leak_judge_call_is_still_charged() -> None:
    payload, _, stored = _checked("conceptual")
    charges: list[Charge] = []

    check_leak(payload, stored, charges=charges, client=_Client(_reply("not json")))

    (charge,) = charges
    assert (charge.purpose, charge.error_kind) == ("leak_judge", "invalid_json")
    assert charge.cost_usd > 0


def test_final_value_in_the_text_is_a_leak_unless_it_is_a_given() -> None:
    payload, _, stored = _checked("numeric")
    told = copy.deepcopy(payload)
    told["problem_text"] += " Check that you get about 0.0317."
    client = _Client()

    result = check_leak(told, stored, charges=[], client=client)

    assert result is not None and result.check == "leak"
    assert client.sent == []

    answer = stored.steps[-1].checks[-1].model_copy(update={"expected_value": "3.2"})
    last = stored.steps[-1].model_copy(update={"checks": [answer]})
    given = stored.model_copy(update={"steps": [*stored.steps[:-1], last]})

    assert check_leak(payload, given, charges=[], client=client) is None
