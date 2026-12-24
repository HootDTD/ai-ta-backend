"""Contracts 6.1 item 12: a script whose values do not satisfy the stored equations is wrong.

Stored equations are model-written in module E, so none reaches the parser unchecked.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any
from unittest.mock import Mock

import pytest
import sympy

from apollo.stages import residual
from apollo.stages.residual import ResidualReport, check_residuals
from apollo.stages.safe_expr import ExpressionError, check_expression
from apollo.stages.script_schema import ProblemFacts
from apollo.stages.sympy_eval import evaluate, exact
from apollo.stages.tests.source_scan import REPO

Plan = Sequence[tuple[str, str]]


def _trapezoid_plan() -> Plan:
    return [
        ("h", "(b - a)/n"),
        ("f0", "1/a"),
        *((f"f{i}", f"1/(a + {i}*h)") for i in (1, 2, 3)),
        ("f4", "1/b"),
        ("T", "(h/2)*(f0 + 2*f1 + 2*f2 + 2*f3 + f4)"),
    ]


def _simpson_plan() -> Plan:
    return [
        ("h", "(b - a)/n"),
        ("f0", "sqrt(a)"),
        *((f"f{i}", f"sqrt(a + {i}*h)") for i in (1, 2, 3)),
        ("f4", "sqrt(b)"),
        ("Sn", "(h/3)*(f0 + 4*f1 + 2*f2 + 4*f3 + f4)"),
    ]


_AREA = ("v2", "A1*v1/A2")
PLANS: dict[str, Plan] = {
    "bernoulli_horizontal_pipe_find_p2": [_AREA, ("P2", "P1 + rho*(v1**2 - v2**2)/2")],
    "bernoulli_height_change_find_v2": [("v2", "sqrt(v1**2 + 2*g*(h1 - h2))")],
    "continuity_area_change_find_v2": [_AREA],
    "volumetric_flow_rate_find_Q": [("Q", "A*v")],
    "bernoulli_full_find_p2": [_AREA, ("P2", "P1 + rho*(v1**2 - v2**2)/2 + rho*g*(h1 - h2)")],
    "gdp_identity": [("NX", "X - M"), ("GDP", "C + INV + G + NX")],
    "net_exports_sign": [("NX", "X - M")],
    "nnp_chain": [("GNP", "GDP + RIN - ROUT"), ("NNP", "GNP - DEP")],
    "real_gdp_from_deflator": [("realGDP", "nomGDP/(PI/100)")],
    "real_gdp_growth": [("growth", "(g2 - g1)/g1*100")],
    "trapezoidal_one_over_x_n4": _trapezoid_plan(),
    "simpson_sqrt_x_n4": _simpson_plan(),
}
WRONG: dict[str, Plan] = {
    "bernoulli_horizontal_pipe_find_p2": [_AREA, ("P2", "P1 + rho*(v2**2 - v1**2)/2")],
    "bernoulli_full_find_p2": [_AREA, ("P2", "P1 + rho*(v1**2 - v2**2)/2 + rho*g*(h2 - h1)")],
    "gdp_identity": [("NX", "M - X"), ("GDP", "C + INV + G + NX")],
    "real_gdp_growth": [("growth", "(g2 - g1)/g2*100")],
    "real_gdp_from_deflator": [("realGDP", "nomGDP*(PI/100)")],
}


def _packaged() -> dict[str, dict[str, Any]]:
    paths = REPO.glob("apollo/subjects/*/concepts/*/problems/*.json")
    return {payload["id"]: payload for payload in (json.loads(p.read_text()) for p in paths)}


def _run_plan(problem_id: str, plan: Plan) -> tuple[ProblemFacts, dict[str, sympy.Expr]]:
    facts = ProblemFacts.from_payload(_packaged()[problem_id])
    values: dict[str, sympy.Expr] = {k: exact(v) for k, v in facts.given_values.items()}
    for symbol, expression in plan:
        values[symbol] = evaluate(check_expression(expression, names=values), values)
    return facts, values


def _facts(*equations: str, substitution: dict[str, str] | None = None) -> ProblemFacts:
    steps: list[dict[str, Any]] = [
        {"id": f"e{index}", "entry_type": "equation", "content": {"symbolic": text}}
        for index, text in enumerate(equations)
    ]
    if substitution:
        content = {"substitution": substitution}
        steps.append({"id": "s", "entry_type": "simplification", "content": content})
    return ProblemFacts(problem_text="", given_values={}, target_unknown="", steps=tuple(steps))


def _values(**numbers: object) -> dict[str, sympy.Expr]:
    return {name: exact(number) for name, number in numbers.items()}


@pytest.mark.parametrize("problem_id", PLANS)
def test_correct_plans_leave_zero_residual(problem_id: str) -> None:
    facts, values = _run_plan(problem_id, PLANS[problem_id])

    report = check_residuals(facts, values)

    assert report.mismatches == ()
    assert report.checked >= 1


@pytest.mark.parametrize("problem_id", WRONG)
def test_wrong_plans_are_caught(problem_id: str) -> None:
    facts, values = _run_plan(problem_id, WRONG[problem_id])

    assert check_residuals(facts, values).mismatches


def test_unparseable_and_free_symbol_equations_are_not_checkable() -> None:
    facts = _facts("the series converges by comparison", "y = m*x", "y = 2*x", "y = ,")

    report = check_residuals(facts, _values(x=1, y=2))

    assert report == ResidualReport(checked=1, not_checkable=3, mismatches=())


def test_symbol_aliases_work_in_both_directions() -> None:
    facts = _facts("P - 2*deflator", "Q = PI", substitution={"PI": "deflator"})

    assert check_residuals(facts, _values(P=38, PI=19, Q=19)).checked == 2
    assert check_residuals(facts, _values(P=38, deflator=19, Q=19)).checked == 2


def test_display_equations_are_skipped() -> None:
    step = {"id": "d", "entry_type": "equation", "content": {"symbolic": "y = 3", "display": True}}
    facts = ProblemFacts(problem_text="", given_values={}, target_unknown="", steps=(step,))

    assert check_residuals(facts, _values(y=1)) == ResidualReport(0, 0, ())


def test_small_quantities_are_not_hidden_by_an_absolute_floor() -> None:
    facts = _facts("Q - A*v")

    wrong = check_residuals(facts, _values(Q="2e-7", A="1e-5", v="1e-2"))
    right = check_residuals(facts, _values(Q="1e-7", A="1e-5", v="1e-2"))

    assert [step_id for step_id, _ in wrong.mismatches] == ["e0"]
    assert right == ResidualReport(1, 0, ())


def test_every_term_zero_is_zero() -> None:
    assert check_residuals(_facts("y = a*x"), _values(y=0, a=0, x=3)).checked == 1


def test_rounded_up_integer_does_not_fail_its_bound() -> None:
    facts = ProblemFacts.from_payload(_packaged()["trapezoidal_error_bound_find_n"])
    values = _values(a=1, b=2, K=2, Et="0.001", n=13)

    assert check_residuals(facts, values).mismatches
    report = check_residuals(facts, values, rounded_integer_symbols={"n"})
    assert report == ResidualReport(0, 1, ())


@pytest.mark.parametrize(
    "equation",
    [
        "y = __import__('os').system('true')",
        "y = x.__class__",
        "y = (lambda: x)()",
        "y = open('/etc/passwd')",
        "y = x**x**x",
        "y = 10**Rational(1000000000, 1)",
        "y = 10**sqrt(100000000000000)",
    ],
)
def test_hostile_stored_equation_never_reaches_the_parser(
    equation: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    child = Mock(side_effect=AssertionError("reached the parser"))
    monkeypatch.setattr(residual, "in_child", child)

    assert check_residuals(_facts(equation), _values(x=2, y=1)) == ResidualReport(0, 1, ())
    child.assert_not_called()


def test_equation_that_hangs_sympy_is_killed_and_not_checkable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(residual, "_DEADLINE_S", 1.0)
    facts = _facts("y - floor(exp(exp(100)))", "y - x")

    assert check_residuals(facts, _values(x=1, y=1)) == ResidualReport(1, 1, ())


def test_substituted_exponent_is_guarded_before_sympy_sees_it() -> None:
    facts = _facts("y = a**b")

    report = check_residuals(facts, _values(y=1, a="1.05", b=10000000))

    assert report == ResidualReport(0, 1, ())


def test_complex_result_is_not_checkable() -> None:
    assert check_residuals(_facts("y = sqrt(x)"), _values(y=0, x=-4)) == ResidualReport(0, 1, ())


def test_child_job_reports_what_is_left_of_an_equation() -> None:
    # Run in process: coverage does not see the killable child.
    def left_over(text: str, **numbers: object) -> str:
        names = frozenset({"a", "b", "c", "d"}) & (frozenset(numbers) | {"c", "d"})
        return residual._left_over("e", text, names, _values(**numbers), {"d": "c"})

    assert left_over("a - b + c - d", a=2, b=2) == ""
    assert left_over("a - b", a=3, b=2) == "left 1.000E+0 where the largest term is 3.000E+0"
    with pytest.raises(ExpressionError, match="one real number"):
        left_over("a*c - b", a=1, b=2)
