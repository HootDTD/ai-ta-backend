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
from apollo.stages.authoring.tests.test_checks_free import (
    brief,
    fixture_draft,
    formatted,
    prose_target_draft,
)
from apollo.stages.script_eval import evaluate_script
from apollo.stages.script_schema import (
    ProblemFacts,
    ScriptDraft,
    StoredIdeaCheck,
    StoredScript,
)
from apollo.stages.tests.source_scan import REPO
from apollo.stages.tests.test_script_writer import APITimeoutError, _Client, _reply, _StatusError

_NO_LEAK = {"leaked": False, "confidence": 0.9, "quoted_span": None}


def _checked(
    name: str, draft: dict[str, Any] | None = None
) -> tuple[dict[str, Any], ProblemFacts, StoredScript]:
    problem = formatted(draft or fixture_draft(name))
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


def _compared(
    *, same: bool = True, valid: bool = True, disagreeing: tuple[str, ...] = ()
) -> dict[str, Any]:
    return {
        "same_conclusion": same,
        "valid_reasoning": valid,
        "disagreeing_idea_checks": list(disagreeing),
    }


def _cold(facts: ProblemFacts, stored: StoredScript, *replies: Any) -> CheckFailure | None:
    return check_cold_solve(facts, stored, charges=[], client=_Client(*replies))


def test_both_fixture_problems_pass_every_check() -> None:
    """The guard settles the numeric one by itself; only the prose one needs the judge."""
    replies = {
        "numeric": (_reply(_solution(value="0.03169", unit="m^3/s")),),
        "conceptual": (_reply(_solution()), _reply(_compared()), _reply(_NO_LEAK)),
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

    result = _cold(facts, stored, _reply(_solution(expression=expression)), _reply(_compared()))

    assert (result is None) == passes


def test_comparison_is_told_the_problem_the_reference_and_the_cold_solution() -> None:
    """A different valid method is not a failure, and the comparer is told so."""
    _, facts, stored = _checked("conceptual")
    client = _Client(_reply(_solution()), _reply(_compared()))

    check_cold_solve(facts, stored, charges=[], client=client)

    sent = client.payload(1)
    assert sent["problem_text"] == facts.problem_text
    assert [step["content"] for step in sent["reference"]] == [s["content"] for s in facts.steps]
    assert sent["solution"] == {"solution": "Worked steps.", "conclusion": "It diverges."}
    prompt = client.sent[1]["messages"][0]["content"]
    assert "different valid method" in prompt
    assert "disagreeing_idea_checks" in prompt


@pytest.mark.parametrize(
    ("same", "valid", "passes"),
    [(True, True, True), (False, True, False), (True, False, False), (False, False, False)],
)
def test_a_prose_solve_passes_only_with_the_same_conclusion_by_valid_reasoning(
    same: bool, valid: bool, passes: bool
) -> None:
    _, facts, stored = _checked("conceptual")

    result = _cold(facts, stored, _reply(_solution()), _reply(_compared(same=same, valid=valid)))

    assert (result is None) == passes
    if result is not None:
        assert (result.check, result.repairable) == ("cold_solve", False)


@pytest.mark.parametrize(
    ("value", "unit", "passes"),
    [
        ("0.03169", "m^3/s", True),
        ("7.924", "m/s", True),
        (None, None, True),
        ("5.0", "m^3/s", False),
    ],
)
def test_a_number_asked_for_in_words_is_still_checked(
    value: str | None, unit: str | None, passes: bool
) -> None:
    """A prose target must not take a wrong number past the blind solve, whatever
    the comparer says. A solve that ends in words is left to the comparer."""
    _, facts, stored = _checked("numeric", prose_target_draft())
    assert stored.kind == "conceptual"

    result = _cold(facts, stored, _reply(_solution(value=value, unit=unit)), _reply(_compared()))

    assert (result is None) == passes
    if result is not None:
        assert (result.check, result.repairable) == ("cold_solve", False)


def test_the_comparer_is_told_what_the_reference_computes() -> None:
    """The reference steps are prose, so without the values there is nothing to
    hold a conclusion in words to."""
    _, facts, stored = _checked("numeric", prose_target_draft())
    client = _Client(_reply(_solution()), _reply(_compared()))

    check_cold_solve(facts, stored, charges=[], client=client)

    computed = client.payload(1)["computed"]
    assert [(item["symbol"], item["unit"]) for item in computed] == [("v", "m/s"), ("Q", "m^3/s")]
    assert computed[1]["value"].startswith("0.03169")
    assert "computed" in client.sent[1]["messages"][0]["content"]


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


def test_a_stated_final_value_is_a_leak_when_the_target_is_in_words() -> None:
    payload, _, stored = _checked("numeric", prose_target_draft())
    told = copy.deepcopy(payload)
    told["problem_text"] += " Check that you get about 0.0317."
    client = _Client()

    result = check_leak(told, stored, charges=[], client=client)

    assert result is not None and result.check == "leak"
    assert client.sent == []


def test_the_judge_reads_a_prose_problem_the_guard_would_clear_by_itself() -> None:
    """An "=" in the last step makes the guard extract a junk answer, not find it
    in the text, and clear a text that states the verdict."""
    draft = copy.deepcopy(fixture_draft("conceptual"))
    draft["problem_text"] = (
        "The series sum_{n=2}^infinity 1/(sqrt(n) - 1) diverges. Explain why it diverges "
        "by comparing it with a series you already know."
    )
    draft["reference_solution"][-1]["content"]["action"] = (
        "conclude by direct comparison with p = 1/2"
    )
    payload, _, stored = _checked("conceptual", draft)
    assert check_problem_leak(Problem.model_validate(payload)).method == "deterministic"
    charges: list[Charge] = []
    leaked = {"leaked": True, "confidence": 0.9, "quoted_span": "diverges"}

    result = check_leak(payload, stored, charges=charges, client=_Client(_reply(leaked)))

    assert result is not None and (result.check, result.repairable) == ("leak", False)
    assert [charge.purpose for charge in charges] == ["leak_judge"]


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


def _numeric_with_an_idea() -> dict[str, Any]:
    draft = fixture_draft("numeric")
    draft["script"]["steps"][-1]["checks"].append(
        {
            "type": "idea",
            "expected_text": "A larger hole lets out more water each second.",
            "accept": [{"id": "area", "text": "Says the flow rate grows with the area"}],
        }
    )
    return draft


def _idea_texts(stored: StoredScript) -> list[tuple[str, list[str]]]:
    return [
        (check.expected_text, [part.text for part in check.accept])
        for step in stored.steps
        for check in step.checks
        if isinstance(check, StoredIdeaCheck)
    ]


def _scripted(kind: str) -> tuple[ProblemFacts, StoredScript, dict[str, Any]]:
    if kind == "symbolic":
        return (*_symbolic(), _solution(expression="x*exp(x) - exp(x) + C"))
    if kind == "numeric":
        _, facts, stored = _checked("numeric", _numeric_with_an_idea())
        return facts, stored, _solution(value="0.03169", unit="m^3/s")
    _, facts, stored = _checked("conceptual")
    return facts, stored, _solution()


@pytest.mark.parametrize("kind", ["conceptual", "numeric", "symbolic"])
def test_every_idea_check_is_compared_with_the_reference(kind: str) -> None:
    """The idea checks decide whether a student is right, so the comparer reads
    each one, whatever the kind of the script."""
    facts, stored, solved = _scripted(kind)
    assert stored.kind == kind
    client = _Client(_reply(solved), _reply(_compared()))

    assert check_cold_solve(facts, stored, charges=[], client=client) is None

    sent = client.payload(1)["idea_checks"]
    assert [(item["expected_text"], item["accept"]) for item in sent] == _idea_texts(stored)
    assert len({item["check"] for item in sent}) == len(sent) > 0


@pytest.mark.parametrize("kind", ["conceptual", "numeric", "symbolic"])
def test_an_idea_check_that_disagrees_is_a_discard_that_names_it(kind: str) -> None:
    facts, stored, solved = _scripted(kind)
    probe = _Client(_reply(solved), _reply(_compared()))
    check_cold_solve(facts, stored, charges=[], client=probe)
    name = probe.payload(1)["idea_checks"][-1]["check"]

    result = _cold(facts, stored, _reply(solved), _reply(_compared(disagreeing=(name,))))

    assert result is not None and (result.check, result.repairable) == ("cold_solve", False)
    assert name in result.reason


def test_a_script_that_contradicts_its_own_solution_is_discarded() -> None:
    """The reproduction: the reference says diverges, the script's last check says
    converges."""
    draft = fixture_draft("conceptual")
    check = draft["script"]["steps"][-1]["checks"][0]
    check["expected_text"] = "Each term is smaller than 1/n^2, so the series CONVERGES."
    check["accept"][-1]["text"] = "States that the series converges"
    _, facts, stored = _checked("conceptual", draft)
    client = _Client(
        _reply(_solution()), _reply(_compared(disagreeing=("step 2 check 1", "made up")))
    )

    result = check_cold_solve(facts, stored, charges=[], client=client)

    assert "CONVERGES" in client.payload(1)["idea_checks"][-1]["expected_text"]
    assert result is not None
    assert result.reason == "idea checks disagree with the reference: step 2 check 1"


def test_a_disagreement_naming_no_known_check_is_still_a_discard() -> None:
    _, facts, stored = _checked("conceptual")

    result = _cold(
        facts, stored, _reply(_solution()), _reply(_compared(disagreeing=("Each term",)))
    )

    assert result is not None
    assert result.reason == "idea checks disagree with the reference: unnamed"


def test_only_a_prose_script_is_held_to_the_comparers_conclusion() -> None:
    """A number or a function is already judged by code; the comparer is asked
    about their idea checks only."""
    for kind in ("numeric", "symbolic"):
        facts, stored, solved = _scripted(kind)

        assert (
            _cold(facts, stored, _reply(solved), _reply(_compared(same=False, valid=False))) is None
        )
