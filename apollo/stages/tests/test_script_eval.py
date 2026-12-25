"""From a draft to a stored script or a list of reasons (contracts 6.1, rules 9 and 10)."""

from __future__ import annotations

import copy
import dataclasses
import json
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.rounding import format_value
from apollo.stages.script_eval import ScriptEvaluation, evaluate_script
from apollo.stages.script_schema import (
    ProblemFacts,
    ScriptDraft,
    StoredNumericCheck,
    StoredScript,
    evaluation_inputs,
)

_REPO = Path(__file__).resolve().parents[3]
_FIXTURES = Path(__file__).parent / "fixtures" / "scripts"
_TRAPEZOID_T = Decimal("0.69702380952380952380952380952")


def _load(name: str) -> tuple[dict[str, Any], ProblemFacts]:
    document = json.loads((_FIXTURES / f"{name}.json").read_text())
    payload = json.loads((_REPO / document["problem_file"]).read_text())
    return document["draft"], ProblemFacts.from_payload(payload)


def _packaged(relative: str) -> ProblemFacts:
    return ProblemFacts.from_payload(json.loads((_REPO / "apollo/subjects" / relative).read_text()))


def _run(
    draft: dict[str, Any], facts: ProblemFacts, *, material_doc_ids: tuple[int, ...] = ()
) -> ScriptEvaluation:
    return evaluate_script(
        ScriptDraft.model_validate(draft), facts, material_doc_ids=material_doc_ids
    )


def _stored(evaluation: ScriptEvaluation) -> StoredScript:
    assert evaluation.failures == ()
    assert evaluation.usable and evaluation.stored is not None
    return evaluation.stored


def _numeric(script: StoredScript) -> dict[str, StoredNumericCheck]:
    return {
        check.symbol: check
        for step in script.steps
        for check in step.checks
        if isinstance(check, StoredNumericCheck)
    }


def _failures(evaluation: ScriptEvaluation) -> list[tuple[str, str]]:
    assert not evaluation.usable and evaluation.stored is None
    return [
        (failure.kind, f"{failure.where}: {failure.message}") for failure in evaluation.failures
    ]


def _one_failure(evaluation: ScriptEvaluation, kind: str, *words: str) -> None:
    failures = _failures(evaluation)
    assert [found for found, _ in failures] == [kind], failures
    for word in words:
        assert word in failures[0][1], failures


def _check(draft: dict[str, Any], step: int, index: int = 0) -> dict[str, Any]:
    found: dict[str, Any] = draft["steps"][step]["checks"][index]
    return found


def _input(
    symbol: str, kind: str = "given", *, value: str | None = None, **source: Any
) -> dict[str, Any]:
    return {
        "symbol": symbol,
        "latex": symbol,
        "unit": None,
        "source": {"kind": kind, "doc_id": None, "locator": None, "note": ""} | source,
        "value": value,
    }


def _numeric_check(symbol: str, expression: str, claimed: str, **extra: Any) -> dict[str, Any]:
    return {
        "type": "numeric",
        "symbol": symbol,
        "latex": symbol,
        "expression": expression,
        "unit": None,
        "value_kind": "real",
        "bound": [],
        "claimed_value": claimed,
    } | extra


def _script(
    facts: ProblemFacts, inputs: list[dict[str, Any]], checks: list[dict[str, Any]], answer: str
) -> dict[str, Any]:
    """One step that covers the whole reference solution."""
    return {
        "route": "Work it out.",
        "constants": [],
        "answer": {"symbol": answer, "unit": None},
        "steps": [
            {
                "covers": [step["id"] for step in facts.steps],
                "name": "The calculation",
                "instruction": "Compute it.",
                "why": "It is what was asked.",
                "usual_mistake": "Slipping in the algebra.",
                "hints": {"nudge": "Start from what is known."},
                "retrieval_query": "the calculation",
                "formula": {"name": "the governing relation", "aliases": []},
                "inputs": inputs,
                "checks": checks,
            }
        ],
    }


def _one_step_trapezoid() -> tuple[dict[str, Any], ProblemFacts]:
    draft, facts = _load("calc_trapezoid_04")
    step = draft["steps"][-1]
    step["covers"] = [item["id"] for item in facts.steps]
    step["inputs"] = [_input("a"), _input("b"), _input("n")]
    step["checks"] = [c for s in draft["steps"] for c in s["checks"] if c["type"] == "numeric"]
    draft["steps"] = [step]
    return draft, facts


def test_expected_value_is_sympy_evaluation() -> None:
    """Rule 9: the stored value is SymPy's, even where the claim differs by rounding."""
    draft, facts = _load("calc_trapezoid_04")
    _check(draft, -1)["claimed_value"] = "0.69703"

    final = _numeric(_stored(_run(draft, facts)))["T"]

    assert final.claimed_value == "0.69703"
    assert abs(Decimal(final.expected_value) - _TRAPEZOID_T) < Decimal("1e-25")
    assert final.expected_exact == "1171/1680"


def test_undeclared_name_makes_script_unusable() -> None:
    """Rule 9: a name with no value from code can never enter a calculation."""
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 0)["expression"] = "A1*v1/A2 + q*0"

    _one_failure(_run(draft, facts), "format", "step 1", "undeclared name 'q'")


@pytest.mark.parametrize(
    ("name", "expected", "kind"),
    [
        ("fluid_bernoulli_01", {"v2": ("4", "0"), "P2": ("194000", "0")}, "numeric"),
        (
            "macro_real_gdp_growth",
            {"change": ("10739", "0"), "growth": ("375.555167", "1.75")},
            "numeric",
        ),
        (
            "calc_trapezoid_04",
            {
                "h": ("0.25", "0"),
                "f0": ("1", "0"),
                "f1": ("0.8", "0"),
                "f2": ("0.666667", "0"),
                "f3": ("0.571429", "0"),
                "f4": ("0.5", "0"),
                "T": ("0.697024", "0.00025"),
            },
            "numeric",
        ),
        ("calc_ibp_01", {}, "symbolic"),
        ("calc_limit_comparison_02", {"c": ("1", "0")}, "conceptual"),
    ],
)
def test_five_hand_written_scripts_are_usable(
    name: str, expected: dict[str, tuple[str, str]], kind: str
) -> None:
    """script_sympy.data.md section 3: values and tolerances of the hand-written scripts."""
    script = _stored(_run(*_load(name)))

    found = _numeric(script)
    assert set(found) == set(expected)
    for symbol, (value, tolerance) in expected.items():
        assert format_value(Decimal(found[symbol].expected_value)) == format_value(Decimal(value))
        assert format_value(Decimal(found[symbol].tol_abs), 3) == tolerance, symbol
    assert script.kind == kind


def test_code_fills_every_field_a_draft_cannot() -> None:
    """6.1: display, worked lines, diagnostics, input values and samples come from code."""
    script = _stored(_run(*_load("fluid_bernoulli_01")))

    final = script.steps[2]
    assert (
        final.formula.display == r"P_2 = P_1 + \frac{\rho \cdot \left(v_1^{2} - v_2^{2}\right)}{2}"
    )
    pressure = _numeric(script)["P2"]
    assert pressure.worked_line.endswith(r"= 194000\ \mathrm{Pa}")
    assert {d.category for d in pressure.diagnostics} >= {"sign", "wrong_input", "units"}
    assert {i.symbol: (i.value, i.verified) for i in final.inputs}["v2"] == ("4", True)
    assert script.checks_summary.residual.checked == 2
    assert script.steps[1].formula.display == ""

    antiderivative = _stored(_run(*_load("calc_ibp_01"))).steps[-1]
    assert len(antiderivative.checks[0].model_dump()["samples"]) == 7
    # The expression of a symbolic check is its answer, so it is not a formula to show.
    assert antiderivative.formula.display == ""


def test_same_step_result_counts_toward_tolerance() -> None:
    """Rule 10: a result carried inside one step gets the tolerance of a carried one."""
    script = _stored(_run(*_one_step_trapezoid()))

    step = script.steps[0]
    final = _numeric(script)["T"]
    assert Decimal(final.tol_abs) == Decimal("0.00025")
    verdict = judge_numeric("T = 0.69703", final, inputs=evaluation_inputs(step, 6))
    assert verdict.is_accepted


def test_same_step_result_gets_a_rounding_diagnostic() -> None:
    draft, facts = _load("macro_real_gdp_growth")
    step = draft["steps"][2]
    step["covers"] = [item["id"] for item in facts.steps]
    step["inputs"] = [_input("g1"), _input("g2")]
    step["checks"] = draft["steps"][1]["checks"] + step["checks"]
    draft["steps"] = [step]

    growth = _numeric(_stored(_run(draft, facts)))["growth"]

    assert Decimal(growth.tol_abs) > 0
    assert ("rounding", "change") in {(d.category, d.part) for d in growth.diagnostics}


def test_wrong_claimed_value_is_a_correctness_failure() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 2)["claimed_value"] = "206000"

    _one_failure(_run(draft, facts), "correctness", "P2", "206000")


@pytest.mark.parametrize(
    ("claimed", "kind"),
    [("4", None), ("4.000 m/s", None), ("about four", "format"), ("2 to 4", "format")],
)
def test_claimed_value_must_be_one_readable_number(claimed: str, kind: str | None) -> None:
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 0)["claimed_value"] = claimed

    evaluation = _run(draft, facts)

    assert [failure.kind for failure in evaluation.failures] == ([kind] if kind else [])


def test_claim_too_short_to_tell_apart_is_refused() -> None:
    """``accept`` alone would take "1" for 0.5, which checks nothing."""
    draft, facts = _load("calc_trapezoid_04")
    _check(draft, 1, 4)["claimed_value"] = "1"

    _one_failure(_run(draft, facts), "correctness", "f4")


@pytest.mark.parametrize(
    ("step", "change", "word"),
    [
        (0, {"expression": "A1*v1/"}, "not an expression"),
        (2, {"unit": "furlongs"}, "units table"),
        (2, {"latex": r"\href{x}"}, "LaTeX"),
    ],
)
def test_a_check_that_cannot_be_read_or_printed_is_reported_once(
    step: int, change: dict[str, str], word: str
) -> None:
    """No follow-on "unused input" or "no earlier check" reason for the same mistake."""
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, step).update(change)

    _one_failure(_run(draft, facts), "format", word)


@pytest.mark.parametrize(
    "change",
    [
        {"expression": "(x - 1)*exp(x) + y"},
        {"verify": {"kind": "derivative_equals", "of": "x*exp(y)"}},
    ],
)
def test_symbolic_check_names_are_held_to_the_same_rules(change: dict[str, Any]) -> None:
    draft, facts = _load("calc_ibp_01")
    _check(draft, -1).update(change)

    _one_failure(_run(draft, facts), "format", "undeclared name 'y'")


def test_symbolic_variable_cannot_be_a_given() -> None:
    draft, facts = _load("calc_ibp_01")
    facts = dataclasses.replace(facts, given_values={"x": 2.0})

    assert any("already has a value" in text for _, text in _failures(_run(draft, facts)))


def test_wrong_formula_fails_the_residual_check() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 2).update(expression="P1 + rho*(v1**2 - v2**2)", claimed_value="188000")

    _one_failure(_run(draft, facts), "correctness", "reference step")


def test_wrong_antiderivative_fails_verification() -> None:
    draft, facts = _load("calc_ibp_01")
    _check(draft, -1)["expression"] = "(x + 1)*exp(x)"

    _one_failure(_run(draft, facts), "correctness", "derivative")


def test_evaluation_without_one_real_number_is_a_correctness_failure() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 0)["expression"] = "A1*v1/(A2 - A2)"

    _one_failure(_run(draft, facts), "correctness", "v2")


def test_unused_input_and_own_result_as_input_fail() -> None:
    """Walkthrough shows the inputs first, so they are exactly what the student needs."""
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][0]["inputs"].append(_input("P1"))
    draft["steps"][2]["inputs"].append(_input("P2", "step"))

    failures = _failures(_run(draft, facts))

    assert sorted(kind for kind, _ in failures) == ["format", "format"]
    assert any("P1" in text and "not used" in text for _, text in failures)
    assert any("P2" in text and "own result" in text for _, text in failures)


def test_two_checks_in_one_step_share_inputs() -> None:
    """Each check uses a subset; the union over the step is what must match."""
    facts = _packaged("fluid_mechanics/concepts/bernoulli_principle/problems/problem_04.json")
    draft = _script(
        facts,
        [_input("A"), _input("v")],
        [
            _numeric_check("twice_area", "2*A", "0.03"),
            _numeric_check("Q", "twice_area*v/2", "0.06"),
        ],
        "Q",
    )

    assert set(_numeric(_stored(_run(draft, facts)))) == {"twice_area", "Q"}


def test_given_value_comes_from_the_problem_row_not_the_draft() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][0]["inputs"][1]["value"] = "999"

    script = _stored(_run(draft, facts))

    assert _numeric(script)["v2"].expected_value == "4"
    assert Decimal(script.steps[0].inputs[1].value) == 2


@pytest.mark.parametrize(
    ("change", "word"),
    [
        ({"doc_id": 7}, None),
        ({"doc_id": 8}, "document"),
        ({"doc_id": None}, "document"),
        ({"value": "about ten"}, "number"),
        ({"value": "1e999999999"}, "number"),
        ({"note": " "}, "note"),
    ],
)
def test_material_input_needs_a_retrieved_document(
    change: dict[str, Any], word: str | None
) -> None:
    """A value read from course material is kept, flagged unverified, and traceable."""
    facts = _packaged("fluid_mechanics/concepts/bernoulli_principle/problems/problem_04.json")
    fields = {"doc_id": 7, "note": "Table 2, row water", "value": "4.0"} | change
    value = str(fields.pop("value"))
    draft = _script(
        facts,
        [_input("A"), _input("u", "material", value=value, **fields)],
        [_numeric_check("Q", "A*u", "0.06")],
        "Q",
    )

    evaluation = _run(draft, facts, material_doc_ids=(7,))

    if word is None:
        read = _stored(evaluation).steps[0].inputs[1]
        assert (read.value, read.verified) == ("4.0", False)
    else:
        _one_failure(evaluation, "format", "u", word)


@pytest.mark.parametrize(
    ("mutate", "word"),
    [
        (lambda d: d["steps"][2]["inputs"][0].update(symbol="P9"), "no such given"),
        (lambda d: d["steps"][2]["inputs"][0]["source"].update(kind="constant"), "no constant"),
        (lambda d: d["steps"][2]["inputs"][0]["source"].update(kind="step"), "no earlier"),
    ],
)
def test_input_that_resolves_to_nothing_is_reported_once(mutate: Any, word: str) -> None:
    """The check that needed it is skipped, so the repair call sees one reason, not a cascade."""
    draft, facts = _load("fluid_bernoulli_01")
    mutate(draft)
    if draft["steps"][2]["inputs"][0]["symbol"] == "P9":
        _check(draft, 2)["expression"] = "P9 + rho*(v1**2 - v2**2)/2"

    _one_failure(_run(draft, facts), "format", word)


@pytest.mark.parametrize(
    ("constant", "word"),
    [
        ({}, None),
        ({"value": "nine"}, "number"),
        ({"symbol": "A"}, "already"),
        ({"unit": "furlongs"}, "units table"),
        ({"latex": r"\href{x}"}, "LaTeX"),
    ],
)
def test_constants_are_validated(constant: dict[str, str], word: str | None) -> None:
    facts = _packaged("fluid_mechanics/concepts/bernoulli_principle/problems/problem_04.json")
    fields = {"symbol": "k", "latex": "k", "value": "2", "unit": None, "note": "two"} | constant
    draft = _script(
        facts,
        [_input("A"), _input("v"), _input(str(fields["symbol"]), "constant")],
        [_numeric_check("Q", f"A*v*{fields['symbol']}/{fields['symbol']}", "0.06")],
        "Q",
    )
    draft["constants"] = [fields]

    evaluation = _run(draft, facts)

    if word is None:
        assert _stored(evaluation).steps[0].inputs[2].value == "2"
    else:
        assert any(word in failure.message for failure in evaluation.failures)
        assert {failure.kind for failure in evaluation.failures} == {"format"}


@pytest.mark.parametrize(("answer", "word"), [(None, "P2"), ("v2", "P2"), ("speed", "P2")])
def test_numeric_problem_cannot_declare_no_answer(answer: str | None, word: str) -> None:
    """A numeric problem must not escape its checks."""
    draft, facts = _load("fluid_bernoulli_01")
    draft["answer"]["symbol"] = answer

    _one_failure(_run(draft, facts), "format", word)


def test_answer_must_come_from_the_last_check() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][2]["checks"].append(_numeric_check("extra", "P1", "200000"))

    _one_failure(_run(draft, facts), "format", "last")


@pytest.mark.parametrize(
    ("problem", "inputs", "check", "answer"),
    [
        (
            "calculus_2/concepts/improper_integrals/problems/problem_06.json",
            ["a"],
            _numeric_check("I", "integrate(1/(x*log(x)**2), (x, a, oo))", "1.4427", bound=["x"]),
            "I",
        ),
        (
            "fluid_mechanics/concepts/bernoulli_principle/problems/problem_04.json",
            ["A", "v"],
            _numeric_check("Q", "A*v", "0.06"),
            "Q",
        ),
    ],
)
def test_targets_named_I_and_Q_are_allowed(
    problem: str, inputs: list[str], check: dict[str, Any], answer: str
) -> None:
    facts = _packaged(problem)
    draft = _script(facts, [_input(name) for name in inputs], [check], answer)

    assert _stored(_run(draft, facts)).answer.symbol == answer


def test_reserved_letter_the_problem_does_not_use_is_rejected() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][2]["checks"].insert(0, _numeric_check("I", "P1", "200000"))

    _one_failure(_run(draft, facts), "format", "'I'", "reserved")


def test_bare_number_answer_is_rejected() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][2]["inputs"] = []
    _check(draft, 2)["expression"] = "388000/2"

    _one_failure(_run(draft, facts), "format", "write the calculation, not its result")


@pytest.mark.parametrize(
    ("field", "text"),
    [
        ("name", "Use BERNOULLI here"),
        ("instruction", "Apply Bernoulli's equation."),
        ("why", "An energy balance  along a streamline gives it."),
        ("usual_mistake", "Forgetting a term of bernoulli."),
        ("nudge", "Think of Bernoulli."),
        ("name", "Speed at section 2"),
    ],
)
def test_script_with_formula_in_step_name_is_unusable(field: str, text: str) -> None:
    """Module C's rule 6: what Hoot shows up front must not name the formula."""
    draft, facts = _load("fluid_bernoulli_01")
    step = draft["steps"][2]
    (step["hints"] if field == "nudge" else step)[field] = text

    _one_failure(_run(draft, facts), "format", field)


@pytest.mark.parametrize(("field", "value"), [("expected_text", " "), ("text", " ")])
def test_idea_check_needs_text(field: str, value: str) -> None:
    draft, facts = _load("fluid_bernoulli_01")
    check = _check(draft, 1)
    (check["accept"][0] if field == "text" else check)[field] = value

    _one_failure(_run(draft, facts), "format", "step 2", "empty")


def test_every_procedure_step_must_be_covered() -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][0]["covers"] = ["continuity", "no_such_step"]

    failures = _failures(_run(draft, facts))

    assert [kind for kind, _ in failures] == ["format", "format"]
    assert any("no_such_step" in text for _, text in failures)
    assert any("plan_apply_continuity" in text for _, text in failures)


def test_leak_check_is_weak_for_numbers_already_visible() -> None:
    """A value the student can already see cannot be caught by scanning Hoot's reply."""
    draft, facts = _load("calc_trapezoid_04")
    checks = _numeric(_stored(_run(draft, facts)))
    assert checks["f0"].leak_check == "weak"  # equals the input a
    assert checks["f1"].leak_check == checks["T"].leak_check == "strict"

    bernoulli, shown = _load("fluid_bernoulli_01")
    shown = dataclasses.replace(shown, problem_text=shown.problem_text + " Not 194000 Pa?")
    assert _numeric(_stored(_run(bernoulli, shown)))["P2"].leak_check == "weak"

    literal, _ = _load("fluid_bernoulli_01")
    literal["steps"][0]["checks"].append(_numeric_check("four", "v2*4/4", "4"))
    checks = _numeric(_stored(_run(literal, _load("fluid_bernoulli_01")[1])))
    assert checks["four"].leak_check == "weak"  # equals an earlier result of the step


def test_leak_check_compares_repeating_values_exactly() -> None:
    """2/3 carried from an earlier check is the same number, digits or not."""
    draft, facts = _load("calc_trapezoid_04")
    draft["steps"][1]["checks"].append(_numeric_check("again", "f2*a", "0.6667"))

    assert _numeric(_stored(_run(draft, facts)))["again"].leak_check == "weak"


def test_integer_rounded_up_from_a_bound_is_not_residual_checked() -> None:
    """13 does not satisfy the bound exactly, and that is not a wrong script."""
    facts = ProblemFacts(
        problem_text="Find the smallest n.",
        given_values={"K": 2.0, "Et": 0.001},
        target_unknown="n",
        steps=(
            {
                "id": "bound",
                "entry_type": "equation",
                "content": {"symbolic": "Et - K/(12*n**2)"},
            },
        ),
    )
    draft = _script(
        facts,
        [_input("K"), _input("Et")],
        [_numeric_check("n", "ceiling(sqrt(K/(12*Et)))", "13", value_kind="integer")],
        "n",
    )

    script = _stored(_run(draft, facts))
    assert script.checks_summary.residual.not_checkable == 1

    _check(draft, 0)["claimed_value"] = "12"
    _one_failure(_run(draft, facts), "correctness", "12")
    _check(draft, 0).update(expression="sqrt(K/(12*Et))", claimed_value="12.91")
    assert "format" in [failure.kind for failure in _run(draft, facts).failures]


def test_all_failures_are_reported_together() -> None:
    """The one repair call has to carry every reason."""
    draft, facts = _load("fluid_bernoulli_01")
    draft = copy.deepcopy(draft)
    draft["steps"][0]["name"] = "Continuity"
    draft["steps"][0]["inputs"][0]["unit"] = "furlongs"
    draft["steps"][1]["covers"] = ["nope"]
    _check(draft, 0)["claimed_value"] = "5.000"
    _check(draft, 2)["claimed_value"] = "206000"

    failures = _failures(_run(draft, facts))

    text = " | ".join(message for _, message in failures)
    for word in ("name", "furlongs", "nope", "5.000", "206000", "plan_apply_horizontal"):
        assert word in text
    assert sorted(kind for kind, _ in failures).count("correctness") == 2


@settings(max_examples=20, deadline=None)
@given(v1=st.decimals("0.1", "10", places=2))
def test_an_honest_claim_is_usable_for_any_given(v1: Decimal) -> None:
    """A claim written to 6 figures never fails, whatever the problem's numbers are."""
    draft, facts = _load("fluid_bernoulli_01")
    facts = dataclasses.replace(facts, given_values=facts.given_values | {"v1": float(v1)})
    pressure = Decimal(200000) - 1500 * v1 * v1
    _check(draft, 0)["claimed_value"] = format_value(2 * v1)
    _check(draft, 2)["claimed_value"] = format_value(pressure)

    assert Decimal(_numeric(_stored(_run(draft, facts)))["P2"].expected_value) == pressure


def test_a_value_too_large_to_round_is_a_failure_not_a_crash() -> None:
    """One bad draft must not abort the course run and lose its cost record."""
    draft, facts = _load("fluid_bernoulli_01")
    _check(draft, 2).update(expression="floor(exp(1000))", claimed_value="1")

    assert any("floor" in text for _, text in _failures(_run(draft, facts)))


@pytest.mark.parametrize(
    "why, named",
    [
        ("Use Bernoulli’s equation here.", True),
        ("Use Bernoulli‘s equation here.", True),
        ("Use BERNOULLI'S   equation here.", True),
        ("Use Bernoulli's equations here.", False),
    ],
)
def test_a_formula_name_is_found_however_the_step_text_punctuates_it(why: str, named: bool) -> None:
    draft, facts = _load("fluid_bernoulli_01")
    draft["steps"][1]["formula"]["aliases"] = []
    draft["steps"][1]["why"] = why

    evaluation = _run(draft, facts)

    if named:
        _one_failure(evaluation, "format", "why names the formula")
    else:
        assert evaluation.usable
