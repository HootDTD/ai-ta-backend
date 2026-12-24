"""Rule 9 and P8: a model-written expression is allowlisted before anything can run it."""

from __future__ import annotations

import ast
import builtins
import subprocess
import sys
import time
from collections.abc import Callable
from decimal import Decimal
from fractions import Fraction
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from apollo.stages.safe_expr import (
    CheckedExpression,
    ExpressionError,
    check_equation,
    check_expression,
    evaluate_exact,
    guard_exponents,
    perturbations,
    symbol_name_problem,
)

_NAMES = ("a", "b", "x", "rho", "v1", "v2", "P1")


def _check(source: str, *bound: str) -> CheckedExpression:
    return check_expression(source, names=[n for n in _NAMES if n not in bound], bound=bound)


def _value(source: str, **values: str) -> Fraction | Decimal:
    exact = {name: Fraction(text) for name, text in values.items()}
    return evaluate_exact(_check(source), exact)


def _forbid(*_: Any, **__: Any) -> Any:
    raise AssertionError("model-written text reached eval or exec")


@pytest.mark.parametrize(
    "source",
    [
        "(1).__class__.__mro__",
        "__import__('os').getcwd()",
        "a.__class__",
        "__builtins__",
        "sqrt.__globals__",
    ],
)
def test_expression_with_dunder_is_rejected_before_parse(
    source: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_compile: Callable[..., Any] = builtins.compile

    def ast_only(*args: Any, **kwargs: Any) -> Any:
        # ast.parse is compile() with this flag: it builds a tree and runs nothing.
        assert args[3] & ast.PyCF_ONLY_AST
        return real_compile(*args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(builtins, "eval", _forbid)
        patched.setattr(builtins, "exec", _forbid)
        patched.setattr(builtins, "compile", ast_only)
        with pytest.raises(ExpressionError):
            _check(source)
        with pytest.raises(ExpressionError):
            check_equation(source)
        assert _value("a + 1", a="2") == 3


@pytest.mark.parametrize(
    "source",
    [
        "a.real",
        "a[0]",
        "'a'",
        "b'a'",
        "1j",
        "True",
        "None",
        "a < b",
        "a and b",
        "not a",
        "lambda: a",
        "sqrt(x=a)",
        "Max(*a)",
        "(a := 1)",
        "a if b else x",
        "[a, b]",
        "(a, b)",
        "a % b",
        "a // b",
        "a @ b",
        "a & b",
        "~a",
        "a = b",
        "a == b",
        "",
        "   ",
        "a +",
        "a\x00",
        "eval(a)",
        "gamma(a)",
        "Rational(1, 2)",
        "a(b)",
        "sqrt(a)(b)",
        "sqrt",
        "sqrt()",
        "sqrt(a, b)",
        "log(a, b)",
        "Min(a)",
        "Max(a, b, x)",
        "oo",
        "limit(1/x, x, oo)",
        "a**b**x",
        "a**sqrt(b**2)",
        "a**65",
        "a**-65",
        "a**65.5",
        "a**(8*9)",
        "(a**64)**64",
        "(sqrt(a**16) + b)**8",
        "a**(1/0)",
        "a*1000000000000001",
        "1e999",
        "a + " * 100 + "a",
        "-" * 150 + "a",
        "a" + " " * 399 + "+ b",
    ],
)
def test_disallowed_syntax_is_rejected(source: str) -> None:
    with pytest.raises(ExpressionError):
        _check(source)


@pytest.mark.parametrize(
    "source",
    [
        "limit(x, a, 1)",
        "limit(x, x)",
        "diff(x, x, 2)",
        "integrate(x, (x, 0))",
        "integrate(x, (a, 0, 1))",
        "integrate(x, (x, (0, 1), 2))",
        "Sum(x, x)",
        "Sum(x, (x, 0, 1), a)",
        "x + limit(x, x, 0)",
        "limit((x, x), x, 0)",
    ],
)
def test_calculus_calls_have_one_shape_each(source: str) -> None:
    with pytest.raises(ExpressionError):
        _check(source, "x")


def test_calculus_calls_need_bound_variables_and_exclude_them_from_the_names() -> None:
    for source in (
        "limit((1 + a/x)**x, x, oo)",
        "integrate(a*x**2, (x, 0, b))",
        "integrate(a*x, x)",
        "diff(a*x, x)",
        "Sum(a/x**2, (x, 1, oo))",
    ):
        checked = _check(source, "x")
        assert checked.uses_calculus
        assert "x" not in checked.names
        assert checked.bound == {"x"}
        with pytest.raises(ExpressionError, match="calculus"):
            evaluate_exact(checked, {"a": Fraction(1), "b": Fraction(1)})
    with pytest.raises(ExpressionError, match="both"):
        check_expression("x", names=["x"], bound=["x"])


def test_checked_expression_records_what_the_evaluator_needs() -> None:
    checked = _check("P1 + rho*(v1^2 - v2**2)/2 + 0.5")
    assert checked.source == "P1 + rho*(v1^2 - v2**2)/2 + 0.5"
    assert checked.names == {"P1", "rho", "v1", "v2"}
    assert not checked.uses_calculus
    assert sorted(checked.literals) == [Fraction(1, 2), 2, 2, 2]
    assert not checked.is_literal_only
    assert _check("-194000/1").is_literal_only
    assert not _check("pi/16").is_literal_only
    assert not _check("sqrt(2)").is_literal_only


@settings(max_examples=300, deadline=1000)
@given(
    st.one_of(
        st.text(max_size=450),
        st.text(alphabet="abx0123456789eE+-*/^().,= _[]'", max_size=450),
        st.lists(
            st.sampled_from(["a", "9", "1e15", "**", "*", "-", "(", ")", "sqrt(", "exp(", "pi"]),
            max_size=60,
        ).map("".join),
    )
)
def test_arbitrary_text_is_accepted_or_raises_expression_error(source: str) -> None:
    values = {"a": Fraction("1e15"), "b": Fraction(3, 7), "x": Fraction(-2)}
    for run in (
        lambda: evaluate_exact(_check(source), values),
        lambda: check_equation(source),
        lambda: _check(source, "x"),
    ):
        try:
            run()
        except ExpressionError:
            pass


def test_reserved_letters_only_when_the_problem_uses_them() -> None:
    for letter in "IENSOQ":
        assert symbol_name_problem(letter) is not None
        assert symbol_name_problem(letter, problem_names={letter}) is None
    for name in ("a", "v1", "Sn", "rho", "e", "gamma", "Q_in"):
        assert symbol_name_problem(name) is None, name


@pytest.mark.parametrize(
    "name",
    ["", "1a", "a b", "a.b", "ρ", "_a", "__class__", "lambda", "in", "match", "case", "_"]
    + ["sqrt", "log", "Min", "Sum", "limit", "Rational", "pi", "oo"]
    + ["Integer", "Float", "Symbol", "Function", "True", "False", "None"],
)
def test_names_that_python_or_sympy_would_read_differently_are_rejected(name: str) -> None:
    assert symbol_name_problem(name, problem_names={name}) is not None


@pytest.mark.parametrize("name", ["E", "e", "gamma"])
def test_undeclared_name_is_named_in_the_error(name: str) -> None:
    with pytest.raises(ExpressionError, match=f"'{name}'"):
        _check(f"a*{name}**2")


@pytest.mark.parametrize(
    ("source", "values"),
    [
        ("a**b", {"a": "1.05", "b": "1e7"}),
        ("a**(b*x)", {"a": "1.05", "b": "1000", "x": "3"}),
        ("a**-b", {"a": "1.05", "b": "2001"}),
        ("(a**b)**x", {"a": "1.05", "b": "1000", "x": "1000"}),
        ("a**sqrt(b)", {"a": "2", "b": "1e14"}),
    ],
)
def test_symbolic_exponent_is_bounded(source: str, values: dict[str, str]) -> None:
    checked = _check(source)
    exact = {name: Fraction(text) for name, text in values.items()}
    started = time.monotonic()
    with pytest.raises(ExpressionError, match="exponent"):
        guard_exponents(checked, exact)
    with pytest.raises(ExpressionError, match="exponent"):
        evaluate_exact(checked, exact)
    assert time.monotonic() - started < 1


def test_exponent_within_the_bound_and_exponents_on_a_bound_variable_pass() -> None:
    guard_exponents(_check("a**b"), {"a": Fraction("1.05"), "b": Fraction(2000)})
    guard_exponents(_check("Sum(a**x, (x, 0, b))", "x"), {"a": Fraction(2), "b": Fraction(10)})
    guard_exponents(_check("a**integrate(x, (x, 0, 1))", "x"), {"a": Fraction(2)})
    assert _value("(a**2 + b**2)**0.5", a="3", b="4") == 5


@pytest.mark.parametrize(
    ("source", "values", "expected"),
    [
        ("sqrt(a)", {"a": "2"}, "1.4142135623730950488016887242096980785696718753769"),
        ("exp(a)", {"a": "1"}, "2.7182818284590452353602874713526624977572470937000"),
        ("ln(a) - log(a)", {"a": "10"}, "0"),
        ("a**0.5", {"a": "0.25"}, "0.5"),
        ("2*pi*a", {"a": "1"}, "6.2831853071795864769252867665590057683943387987502"),
        ("sin(a) + cos(a) + tan(a)", {"a": "0"}, "1"),
        ("asin(a) + acos(a) - pi/2 + atan(a - a)", {"a": "0.5"}, "0"),
        ("Abs(a) + floor(a) + ceiling(a)", {"a": "-2.5"}, "-2.5"),
        ("Min(a, b) + 10*Max(a, b)", {"a": "1", "b": "3"}, "31"),
        ("-a + +b", {"a": "1", "b": "3"}, "2"),
    ],
)
def test_functions_evaluate(source: str, values: dict[str, str], expected: str) -> None:
    assert abs(Decimal(str(float(_value(source, **values)))) - Decimal(expected)) < Decimal("1e-15")


def test_roots_keep_fifty_digits_and_decimal_inputs_are_exact() -> None:
    root = evaluate_exact(_check("sqrt(a)*a"), {"a": Decimal("2")})
    assert str(root).startswith("2.828427124746190097603377448419396157139343750753")
    assert evaluate_exact(_check("a/3"), {"a": Decimal("0.3")}) == Fraction(1, 10)


@pytest.mark.parametrize(
    ("source", "values"),
    [
        ("1/a", {"a": "0"}),
        ("a**-1", {"a": "0"}),
        ("sqrt(2)/a", {"a": "0"}),
        ("sqrt(a)", {"a": "-1"}),
        ("ln(a)", {"a": "0"}),
        ("ln(a)", {"a": "-1"}),
        ("a**0.5", {"a": "-1"}),
        ("asin(a)", {"a": "2"}),
        ("sin(a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a*a)", {"a": "1e15"}),
        ("exp(exp(exp(a)))", {"a": "100"}),
        ("floor(exp(a))", {"a": "1e15"}),
        ("a**64*a**64*a**64*a**64*a**64*a**64*a**64*a**64*a**64", {"a": "1e60"}),
        ("(a*a*a*a*a*a*a*a*a*a)**64", {"a": "1e60"}),
        ("a + b", {"a": "1"}),
    ],
)
def test_evaluation_failures_are_expression_errors(source: str, values: dict[str, str]) -> None:
    with pytest.raises(ExpressionError):
        _value(source, **values)


@pytest.mark.parametrize("value", ["NaN", "Infinity", "1e999999999"])
def test_a_non_finite_or_enormous_input_is_an_expression_error(value: str) -> None:
    with pytest.raises(ExpressionError):
        evaluate_exact(_check("a"), {"a": Decimal(value)})


_Built = tuple[str, "Fraction | None"]
_LEAVES = st.sampled_from(["a", "b", "x", "2", "3", "0.1", "1.05"])


def _combine(operator: str, left: _Built, right: _Built) -> _Built:
    text = f"({left[0]} {operator} {right[0]})"
    one, two = left[1], right[1]
    if one is None or two is None or (operator == "/" and two == 0):
        return text, None
    results = {"+": one + two, "-": one - two, "*": one * two}
    return text, results[operator] if operator in results else one / two


@st.composite
def _arithmetic(draw: st.DrawFn) -> tuple[_Built, dict[str, Fraction]]:
    values = {
        name: draw(st.fractions(min_value=-100, max_value=100, max_denominator=50))
        for name in ("a", "b", "x")
    }

    def leaf(name: str, power: int) -> _Built:
        base = values[name] if name in values else Fraction(name)
        if power == 1:
            return name, base
        return f"{name}**{power}", None if base == 0 and power < 0 else base**power

    tree = draw(
        st.recursive(
            st.builds(leaf, _LEAVES, st.sampled_from([1, 1, 2, 3, -2])),
            lambda inner: st.builds(_combine, st.sampled_from("+-*/"), inner, inner),
            max_leaves=12,
        )
    )
    return tree, values


@given(_arithmetic())
def test_evaluate_exact_matches_python_fractions(
    case: tuple[_Built, dict[str, Fraction]],
) -> None:
    (source, expected), values = case
    checked = _check(source)
    if expected is None:
        with pytest.raises(ExpressionError):
            evaluate_exact(checked, values)
    else:
        result = evaluate_exact(checked, values)
        assert isinstance(result, Fraction)
        assert result == expected


def test_perturbations_change_one_occurrence_at_a_time() -> None:
    checked = _check("P1 + rho*(v1**2 - v2**2)/2")
    assert [(part, variant.source) for part, variant in perturbations(checked)] == [
        ("rho, v1, v2", "P1 + rho * (v1 ** 2 - v2 ** 2)"),
        ("v1", "P1 + rho * (v1 - v2 ** 2) / 2"),
        ("v2", "P1 + rho * (v1 ** 2 - v2) / 2"),
    ]
    for source in ("0.5*a", "a*0.5", "(1/2)*a", "a*(1/2)", "a/2"):
        assert [(p, v.source) for p, v in perturbations(_check(source))] == [("a", "a")], source
    assert [(p, v.source) for p, v in perturbations(_check("(a + 1)**2"))] == [("a", "a + 1")]
    for source in ("a**3", "a/3", "a + 2", "a**(1/2)", "1/2"):
        assert list(perturbations(_check(source))) == [], source


def test_a_perturbation_is_a_checked_expression_of_its_own() -> None:
    checked = _check("+".join(["a**2"] * 30))
    variants = [variant for _, variant in perturbations(checked)]
    assert len(variants) == 30
    assert evaluate_exact(variants[0], {"a": Fraction(3)}) == 3 + 29 * 9
    assert variants[0].literals.count(Fraction(2)) == 29
    calculus = _check("integrate(x**2, (x, 0, a))/2", "x")
    assert {v.source for _, v in perturbations(calculus)} == {
        "integrate(x, (x, 0, a)) / 2",
        "integrate(x ** 2, (x, 0, a))",
    }


def test_stored_equation_forms() -> None:
    names, text = check_equation(
        "P1 + Rational(1,2)*rho*v1**2 + rho*g*h1 - (P2 + Rational(1,2)*rho*v2^2 + rho*g*h2)"
    )
    assert names == {"P1", "P2", "rho", "v1", "v2", "g", "h1", "h2"}
    assert "^" not in text and "Rational(1, 2)" in text
    assert check_equation("r = 2*pi/(n + 1) = 0.5 m") == (
        frozenset({"r", "n"}),
        "r - 2 * pi / (n + 1)",
    )
    assert check_equation("I - E*Q") == (frozenset({"I", "E", "Q"}), "I - E * Q")
    assert check_equation("F - log(x)") == (frozenset({"F", "x"}), "F - log(x)")


@pytest.mark.parametrize(
    "symbolic",
    [
        "integral u dv = u*v - integral v du",
        "integral u du = u^2/2 + C",
        "a >= b",
        "a == b",
        "a =",
        "f(x) = x",
        "a = Rational(1, b)",
        "a = Rational(0.5, 2)",
        "a = Rational(1)",
        "a = limit(1/n, n, oo)",
        "a = exp + 1",
        "a = __class__",
        "a = 9**9**9",
        "a = x.real",
    ],
)
def test_stored_equation_outside_the_allowlist_is_rejected(symbolic: str) -> None:
    with pytest.raises(ExpressionError):
        check_equation(symbolic)


def test_module_does_not_import_sympy() -> None:
    code = "import sys, apollo.stages.safe_expr; sys.exit('sympy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


@pytest.mark.parametrize("symbolic", ["y = 10**Rational(1000000000, 1)", "y = 10**sqrt(10**14)"])
def test_stored_equation_exponent_built_from_calls_is_rejected(symbolic: str) -> None:
    with pytest.raises(ExpressionError, match="exponent"):
        check_equation(symbolic)
