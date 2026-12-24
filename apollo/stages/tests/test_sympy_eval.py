"""Rules 9 and 10: every expected number comes from exact SymPy, under a deadline."""

from __future__ import annotations

import os
import time
from collections.abc import Collection
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
import sympy
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from apollo.stages import sympy_eval
from apollo.stages.safe_expr import (
    CheckedExpression,
    ExpressionError,
    check_expression,
    evaluate_exact,
)
from apollo.stages.sympy_eval import (
    evaluate,
    exact,
    exact_text,
    rounding_tolerance,
    sample_points,
    to_decimal,
    to_sympy,
    verify_symbolic,
)


def checked(
    source: str,
    values: dict[str, Any] | None = None,
    *,
    bound: Collection[str] = (),
) -> CheckedExpression:
    return check_expression(source, names=list(values or {}), bound=bound)


def number(source: str, *, bound: Collection[str] = (), **inputs: Any) -> Any:
    values = {name: exact(value) for name, value in inputs.items()}
    return evaluate(checked(source, values, bound=bound), values)


_LEAVES = st.one_of(
    st.sampled_from(["a", "b", "c"]),
    st.integers(0, 20).map(str),
    st.sampled_from(["0.5", "0.1", "2.25"]),
)


def _nodes(children: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    return st.one_of(
        st.tuples(children, st.sampled_from("+-*/"), children).map(
            lambda part: f"({part[0]} {part[1]} {part[2]})"
        ),
        st.tuples(children, st.integers(-3, 3)).map(lambda part: f"({part[0]})**({part[1]})"),
        children.map(lambda child: f"(-{child})"),
    )


_DECIMALS = st.decimals(min_value=-50, max_value=50, places=3)


@given(source=st.recursive(_LEAVES, _nodes, max_leaves=8), a=_DECIMALS, b=_DECIMALS, c=_DECIMALS)
@settings(max_examples=150, deadline=None)
def test_sympy_and_fraction_evaluators_agree(
    source: str, a: Decimal, b: Decimal, c: Decimal
) -> None:
    values = {"a": a, "b": b, "c": c}
    expression = check_expression(source, names=values)
    try:
        expected = evaluate_exact(expression, {k: Fraction(v) for k, v in values.items()})
    except ExpressionError:
        assume(False)
    assert isinstance(expected, Fraction)

    result = evaluate(expression, {k: exact(v) for k, v in values.items()})

    assert result.is_Rational
    assert Fraction(int(result.p), int(result.q)) == expected


def test_declared_letters_are_plain_symbols() -> None:
    letters: dict[str, Any] = {"I": 2, "E": 3, "Q": 4, "S": 5, "N": 6}

    assert number("I + 10*E + 100*Q + 1000*S + 10000*N", **letters) == 65432


def test_exact_keeps_the_decimal_as_written() -> None:
    assert exact(0.1) == sympy.Rational(1, 10)
    assert exact(1e-7) == sympy.Rational(1, 10_000_000)
    assert exact(Decimal("2859.5")) == sympy.Rational(5719, 2)
    assert number("0.1 + 0.2 - 0.3") == 0


def test_every_allowed_function_maps_to_sympy() -> None:
    symbols = {"x": sympy.Symbol("x", real=True)}
    source = (
        "sqrt(x) + exp(x) + log(x) + ln(x) + sin(x) + cos(x) + tan(x) + asin(x) + acos(x)"
        " + atan(x) + Abs(x) + floor(x) + ceiling(x) + Min(x, 1) + Max(x, 2) + pi - (+x)"
    )
    x = symbols["x"]
    expected = (
        sympy.sqrt(x) + sympy.exp(x) + 2 * sympy.log(x) + sympy.sin(x) + sympy.cos(x)
        + sympy.tan(x) + sympy.asin(x) + sympy.acos(x) + sympy.atan(x) + sympy.Abs(x)
        + sympy.floor(x) + sympy.ceiling(x) + sympy.Min(x, 1) + sympy.Max(x, 2) + sympy.pi - x
    )  # fmt: skip

    assert to_sympy(checked(source, symbols), symbols) == expected


@pytest.mark.parametrize(
    ("source", "bound", "expected"),
    [
        ("integrate(2**(-x), (x, 0, oo))", ["x"], 1 / sympy.log(2)),
        ("integrate(sin(x)**2*cos(x)**2, (x, 0, pi/2))", ["x"], sympy.pi / 16),
        ("limit((n/(n**3 + 1))/(1/n**2), n, oo)", ["n"], sympy.Integer(1)),
        ("integrate(1/x**2, (x, 1, oo))", ["x"], sympy.Integer(1)),
        ("Sum(k, (k, 1, 4))", ["k"], sympy.Integer(10)),
        ("limit(diff(x**2, x), x, 3)", ["x"], sympy.Integer(6)),
    ],
)
def test_calculus_values(source: str, bound: list[str], expected: sympy.Expr) -> None:
    result = evaluate(checked(source, bound=bound), {})

    assert abs(to_decimal(result) - to_decimal(expected)) < Decimal("1e-25")


def test_calculus_builds_limits_and_infinity_and_reports_sympy_failures() -> None:
    # Called directly: in a run this happens in the child, out of coverage's sight.
    improper = checked("integrate(1/x**2, (x, 1, oo))", bound=["x"])
    broken = checked("integrate(Max(sqrt(-1), x), (x, 0, 1))", bound=["x"])

    assert sympy_eval._result(improper, {}) == 1
    with pytest.raises(ExpressionError, match="cannot evaluate"):
        sympy_eval._result(broken, {})


@pytest.mark.parametrize(
    "source",
    [
        "integrate(1/x, (x, 1, oo))",
        "integrate(x**x, (x, 0, 1))",
        "integrate(x, x)",
        "limit(sin(x), x, oo)",
        "diff(x**2, x)",
    ],
)
def test_divergent_and_unevaluated_integrals_are_errors(source: str) -> None:
    with pytest.raises(ExpressionError, match="not one finite real number"):
        evaluate(checked(source, bound=["x"]), {})


@pytest.mark.parametrize(
    "source", ["1/(a - a)", "sqrt(-a)", "log(0*a)", "asin(a + 1)", "exp(exp(exp(a + 100)))"]
)
def test_arithmetic_without_a_real_value_is_an_error(source: str) -> None:
    # The last one would hang inside SymPy if it got that far.
    with pytest.raises(ExpressionError):
        number(source, a=1)


def test_a_missing_value_is_an_error() -> None:
    expression = check_expression("limit(a*x, x, 1)", names=["a"], bound=["x"])

    with pytest.raises(ExpressionError, match="no value for 'a'"):
        evaluate(expression, {})


def test_hung_evaluation_is_killed_at_the_deadline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sympy_eval, "to_sympy", lambda *_: time.sleep(60))
    started = time.monotonic()

    with pytest.raises(ExpressionError, match="timed out"):
        evaluate(checked("limit(x, x, 1)", bound=["x"]), {}, deadline_s=0.5)

    assert time.monotonic() - started < 10


def test_child_that_dies_is_an_error_not_a_hang(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sympy_eval, "to_sympy", lambda *_: os._exit(3))

    with pytest.raises(ExpressionError, match="without a result"):
        evaluate(checked("limit(x, x, 1)", bound=["x"]), {})


@pytest.mark.parametrize(
    ("source", "inputs", "derived", "expected"),
    [
        (
            "(h/2)*(f0 + 2*f1 + 2*f2 + 2*f3 + f4)",
            {"h": "0.25", "f0": 1, "f1": "0.8", "f2": "2/3", "f3": "4/7", "f4": "0.5"},
            ["h", "f0", "f1", "f2", "f3", "f4"],
            "0.00025",
        ),
        ("change / g1 * 100", {"change": 10739, "g1": "2859.5"}, ["change"], "1.75"),
        (
            "(h/3)*(f0 + 4*f1 + 2*f2 + 4*f3 + f4)",
            {"h": 1, "f0": 0, "f1": 1, "f2": "sqrt(2)", "f3": "sqrt(3)", "f4": 2},
            ["h", "f0", "f1", "f2", "f3", "f4"],
            "0.01",
        ),
        ("g2 - g1", {"g1": "2859.5", "g2": "13598.5"}, [], "0"),
        ("change / g1", {"change": 10739, "g1": "2859.5"}, ["elsewhere"], "0"),
    ],
)
def test_tolerance_matches_measured_table(
    source: str, inputs: dict[str, Any], derived: list[str], expected: str
) -> None:
    values = {
        name: sympy.sqrt(int(value[5:-1])) if str(value).startswith("sqrt") else exact(value)
        for name, value in inputs.items()
    }

    tolerance = rounding_tolerance(checked(source, values), values, derived)

    assert abs(tolerance - Decimal(expected)) <= Decimal(expected) / 200


@pytest.mark.parametrize(
    ("source", "inputs", "bound", "expected"),
    [
        # d/dx floor is not a number: 12.35 -> 12.4 or 12.3 crosses no integer,
        # 12.96 -> 13.01 does.
        ("floor(x)", {"x": "12.96"}, [], "1"),
        ("10*Abs(x)", {"x": "1.234"}, [], "0.05"),
        ("Min(10*x, 100) + Max(x, 0)", {"x": "1.234"}, [], "0.055"),
        ("ceiling(x/x)*x", {"x": "1.234"}, [], "0.005"),
        ("integrate(2*t, (t, 0, x))", {"x": "1.234"}, ["t"], "0.012365"),
        # The derivative at 0 is infinite; one side of the input is undefined.
        ("sqrt(x - 1.234) + x", {"x": "1.234"}, [], "0.075710678118654752440084436210"),
    ],
)
def test_tolerance_without_a_derivative_uses_the_largest_change(
    source: str, inputs: dict[str, str], bound: list[str], expected: str
) -> None:
    values = {name: exact(value) for name, value in inputs.items()}
    expression = checked(source, values, bound=bound)

    tolerance = rounding_tolerance(expression, values, ["x"])

    assert abs(tolerance - Decimal(expected)) < Decimal("1e-20")


def test_pi_counts_as_rounding_outside_trig_only() -> None:
    radius = {"r": exact(12)}
    area = rounding_tolerance(checked("pi*r**2", radius), radius, [])
    ceiled = rounding_tolerance(checked("ceiling(pi*r**2)", radius), radius, [])
    angle = {"g": exact("9.81"), "theta": exact(30)}
    slope = checked("g*sin(theta*pi/180)", angle)

    assert abs(area - Decimal("0.72")) < Decimal("1e-20")
    # 452.16, from pi = 3.14, is inside it.
    assert Decimal("452.389342") - Decimal("452.16") < area
    assert ceiled == 1
    assert rounding_tolerance(slope, angle, []) == 0


def test_sample_points_are_inside_the_domain() -> None:
    assert sample_points(0.0, 8.0) == (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0)


def _verify(
    source: str,
    of: str,
    *,
    kind: str = "derivative_equals",
    domain: tuple[float, float] = (0.5, 3.0),
) -> tuple[tuple[float, Decimal], ...]:
    return sympy_eval._symbolic_samples(
        check_expression(source, names=["x", "k"]),
        check_expression(of, names=["x", "k"]),
        kind,
        "x",
        {"k": exact(2)},
        domain,
    )


def test_symbolic_check_accepts_correct_and_rejects_wrong_antiderivative() -> None:
    samples = verify_symbolic(
        check_expression("(x - 1)*exp(x)", names=["x"]),
        check_expression("x*exp(x)", names=["x"]),
        kind="derivative_equals",
        variable="x",
        values={},
        domain=(0.5, 3.0),
    )

    assert [point for point, _ in samples] == list(sample_points(0.5, 3.0))
    at, value = samples[0]
    assert abs(float(value) - (at - 1) * 2.718281828459045**at) < 1e-9
    with pytest.raises(ExpressionError, match="does not equal"):
        verify_symbolic(
            check_expression("(x + 1)*exp(x)", names=["x"]),
            check_expression("x*exp(x)", names=["x"]),
            kind="derivative_equals",
            variable="x",
            values={},
            domain=(0.5, 3.0),
        )


def test_symbolic_check_of_equal_expressions_uses_the_given_values() -> None:
    samples = _verify("k*x + k", "k*(x + 1)", kind="equals")
    zero = _verify("sin(x)**2 + cos(x)**2 - 1", "0*x", kind="equals")

    assert samples[0][1] == 2 * Decimal(str(sample_points(0.5, 3.0)[0])) + 2
    assert all(abs(value) < Decimal("1e-20") for _, value in zero)


def test_symbolic_check_rejects_a_small_relative_error() -> None:
    with pytest.raises(ExpressionError, match="does not equal"):
        _verify("x*1.00000001", "x", kind="equals")


@pytest.mark.parametrize(
    ("source", "of", "kind"),
    [
        ("log(x)", "1/x", "derivative_equals"),
        ("x", "sqrt(x)", "equals"),
        ("floor(x)", "0*x", "derivative_equals"),
    ],
)
def test_symbolic_check_refuses_a_domain_with_an_undefined_point(
    source: str, of: str, kind: str
) -> None:
    with pytest.raises(ExpressionError, match="choose another domain"):
        _verify(source, of, kind=kind, domain=(-3.0, -0.5))


def test_huge_exact_value_has_a_short_text() -> None:
    huge = number("a**b", a="1.05", b=2000) * number("a**b", a="1.05", b=2000)
    long = number("a**b", a="1.05", b=200)

    assert exact_text(exact("2.5")) == "5/2"
    assert exact_text(huge).startswith("5.71736975")
    assert len(exact_text(huge)) < 50
    assert len(str(long)) > 200
    assert exact_text(long) == str(to_decimal(long))
