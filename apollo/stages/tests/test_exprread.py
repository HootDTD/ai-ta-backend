"""The reader for a student's expression: a closed grammar, never ``eval``."""

from __future__ import annotations

import math
import time
from collections.abc import Callable
from decimal import Decimal
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apollo.stages.exprread import matches_samples, read_constant, read_expression

_Function = Callable[[float], float]


def _value(fn: _Function, x: float) -> float | None:
    try:
        result = fn(x)
    except (ValueError, ArithmeticError):
        return None
    return result if math.isfinite(result) else None


def _samples(
    fn: _Function, low: float, high: float, count: int = 21
) -> list[tuple[float, Decimal]]:
    points = [low + (high - low) * (i + 0.5) / count for i in range(count)]
    return [(x, Decimal(repr(fn(x)))) for x in points]


def _read(text: str) -> _Function:
    fn = read_expression(text, "x")
    assert fn is not None, text
    return fn


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("2x", lambda x: 2 * x),
        ("xe^x", lambda x: x * math.exp(x)),
        ("x e^{-x}", lambda x: x * math.exp(-x)),
        ("(1/2) ln x", lambda x: math.log(x) / 2),
        ("1/2*x", lambda x: x / 2),
        ("1/2*x(x + 1)", lambda x: x * (x + 1) / 2),
        ("(1/2)x", lambda x: x / 2),
        ("1/(2x)", lambda x: 1 / (2 * x)),
        ("sin x cos x", lambda x: math.sin(x) * math.cos(x)),
        ("lnx", math.log),
        ("log x", math.log),
        ("sin 2x/4", lambda x: math.sin(2 * x) / 4),
        ("sin x e^x", lambda x: math.sin(x) * math.exp(x)),
        ("sin pi x", lambda x: math.sin(math.pi * x)),
        ("x^2e^x", lambda x: x**2 * math.exp(x)),
        ("x² + 1", lambda x: x**2 + 1),
        ("ln x^2", lambda x: math.log(x**2)),
        ("ln(x)^2", lambda x: math.log(x) ** 2),
        ("sin^2 x", lambda x: math.sin(x) ** 2),
        ("sin^-1 (x/3)", lambda x: math.asin(x / 3)),
        (r"\sin^{-1}(x/3)", lambda x: math.asin(x / 3)),
        ("cos⁻¹ (x/3)", lambda x: math.acos(x / 3)),
        ("arctan x + atan x", lambda x: 2 * math.atan(x)),
        ("sec x + csc x + cot x", lambda x: 1 / math.cos(x) + 1 / math.sin(x) + 1 / math.tan(x)),
        ("|x - 3| + abs(-x)", lambda x: abs(x - 3) + x),
        ("|x||x - 3|", lambda x: x * abs(x - 3)),
        ("√x + √(x + 1) + 3√4x", lambda x: math.sqrt(x) + math.sqrt(x + 1) + 6 * x),
        (r"\frac{1}{2}\ln\left|x\right| \cdot x", lambda x: math.log(x) / 2 * x),
        ("F(x) = (x-1)e^x + C", lambda x: (x - 1) * math.exp(x)),
        ("$y = x^2 + c$.", lambda x: x**2),
        ("2e-1 x", lambda x: 0.2 * x),
        ("-x^2", lambda x: -(x**2)),
        ("+2x", lambda x: 2 * x),
        ("2^-x", lambda x: 2**-x),
        ("exp(x) - π", lambda x: math.exp(x) - math.pi),
    ],
)
def test_student_notation_reads_as_written(text: str, expected: _Function) -> None:
    fn = _read(text)
    for x in (0.3, 0.9, 1.7):
        assert fn(x) == pytest.approx(expected(x)), text


def test_the_variable_is_the_one_asked_for() -> None:
    fn = read_expression("t ln t + c", "t")
    assert fn is not None and fn(2.0) == 2 * math.log(2)
    fn = read_expression("2θ", "θ")
    assert fn is not None and fn(3.0) == 6.0
    assert read_expression("x + 1", "t") is None
    fn = read_expression("x + c", "c")
    assert fn is None
    fn = read_expression("2 + c", "c")
    assert fn is not None and fn(3.0) == 5.0


# A tree is ("x",), ("n", k), (operator, left, right), ("pow", base, k) or (function, arg).
_FUNCTIONS: dict[str, _Function] = {
    "sin": math.sin,
    "cos": math.cos,
    "ln": math.log,
    "sqrt": math.sqrt,
    "exp": math.exp,
    "arctan": math.atan,
    "abs": abs,
}
_TREES = st.recursive(
    st.one_of(st.just(("x",)), st.tuples(st.just("n"), st.integers(0, 20))),
    lambda children: st.one_of(
        st.tuples(st.sampled_from(["+", "-", "*", "/"]), children, children),
        st.tuples(st.just("pow"), children, st.integers(-3, 3)),
        st.tuples(st.sampled_from(sorted(_FUNCTIONS)), children),
    ),
    max_leaves=6,
)
_STYLES = [
    {"times": "*", "power": "^", "ln": "ln", "frac": False},
    {"times": " ", "power": "**", "ln": "log", "frac": False},
    {"times": "", "power": "^", "ln": "ln", "frac": False},
    {"times": r" \cdot ", "power": "^", "ln": r"\ln", "frac": True},
]


def _printed(tree: tuple[Any, ...], style: dict[str, Any]) -> str:
    kind = tree[0]
    if kind == "x":
        return "x"
    if kind == "n":
        return str(tree[1])
    if kind == "pow":
        return f"({_printed(tree[1], style)}){style['power']}({tree[2]})"
    if kind in _FUNCTIONS:
        name = style["ln"] if kind == "ln" else kind
        return f"{name}({_printed(tree[1], style)})"
    left, right = _printed(tree[1], style), _printed(tree[2], style)
    if kind == "/" and style["frac"]:
        return rf"\frac{{{left}}}{{{right}}}"
    mark = style["times"] if kind == "*" else kind
    return f"({left}){mark}({right})"


def _meaning(tree: tuple[Any, ...], x: float) -> float:
    kind = tree[0]
    if kind == "x":
        return x
    if kind == "n":
        return float(tree[1])
    if kind == "pow":
        return math.pow(_meaning(tree[1], x), tree[2])
    if kind in _FUNCTIONS:
        return _FUNCTIONS[kind](_meaning(tree[1], x))
    left, right = _meaning(tree[1], x), _meaning(tree[2], x)
    if kind == "+":
        return left + right
    if kind == "-":
        return left - right
    return left * right if kind == "*" else left / right


@given(tree=_TREES, style=st.sampled_from(_STYLES), x=st.floats(-5, 5))
def test_expression_round_trip(tree: tuple[Any, ...], style: dict[str, Any], x: float) -> None:
    # LaTeX braces nest no deeper than the normaliser undoes for these trees.
    fn = _read(_printed(tree, style))
    expected = _value(lambda at: _meaning(tree, at), x)
    actual = _value(fn, x)
    if expected is None:
        assert actual is None
    else:
        assert actual == pytest.approx(expected, rel=1e-9, abs=1e-12)


def _log_abs(x: float) -> float:
    return math.log(abs(x))


_ANTIDERIVATIVES: list[tuple[_Function, float, float, list[tuple[str, bool]]]] = [
    (
        lambda x: (x - 1) * math.exp(x),
        0.5,
        3.0,
        [("x e^x - e^x + 5 + C", True), ("xe^x + e^x", False), ("F(x) = e^x(x - 1) + C", True)],
    ),
    (
        lambda x: _log_abs((x - 1) / (x + 1)) / 2,
        1.5,
        4.0,
        [
            ("(1/2) ln|x - 1| - (1/2) ln|x + 1| + C", True),
            ("(1/2) ln|x-1| + (1/2) ln|x+1|", False),
        ],
    ),
    (
        lambda x: _log_abs(x + math.sqrt(x**2 - 9)),
        3.5,
        8.0,
        [("ln|x/3 + √(x^2 - 9)/3|", True), ("ln|x - sqrt(x^2 - 9)|", False)],
    ),
    (
        lambda x: x / 2 - math.sin(2 * x) / 4,
        0.2,
        2.5,
        [("x/2 - sin x cos x / 2", True), ("x/2 + sin 2x/4", False), ("-cos^2 x/2", False)],
    ),
    (
        lambda x: x * math.sqrt(9 - x**2) / 2 + 9 * math.asin(x / 3) / 2,
        -2.5,
        2.5,
        [
            ("x sqrt(9-x^2)/2 - 9 arccos(x/3)/2", True),
            ("x sqrt(9 - x^2)/2 + 9 arcsin(x)/2", False),
        ],
    ),
    (
        lambda x: -math.sqrt(9 - x**2),
        -2.5,
        2.5,
        [("7 - √(9 - x^2) + C", True), ("sqrt(9-x^2)", False)],
    ),
    (
        lambda x: math.tan(x) / (2 * math.cos(x)) + _log_abs(1 / math.cos(x) + math.tan(x)) / 2,
        -1.2,
        1.2,
        [
            ("sin x/(2 cos^2 x) + (1/2) ln|(1 + sin x)/cos x| + C", True),
            ("tan x/(2 cos x) - ln|sec x + tan x|/2", False),
        ],
    ),
]


@pytest.mark.parametrize(
    ("answer", "low", "high", "text", "same"),
    [
        (answer, low, high, text, same)
        for answer, low, high, forms in _ANTIDERIVATIVES
        for text, same in forms
    ],
)
def test_equivalent_antiderivatives_accepted_and_wrong_ones_rejected(
    answer: _Function, low: float, high: float, text: str, same: bool
) -> None:
    samples = _samples(answer, low, high)
    assert matches_samples(_read(text), samples, up_to_constant=True) is same


def test_a_constant_offset_matters_only_when_not_up_to_a_constant() -> None:
    samples = _samples(lambda x: x**2, 1.0, 2.0)
    assert matches_samples(_read("x^2 + 1"), samples, up_to_constant=True) is True
    assert matches_samples(_read("x^2 + 1"), samples, up_to_constant=False) is False
    assert matches_samples(_read("x x"), samples, up_to_constant=False) is True


def test_fewer_than_five_evaluable_points_gives_no_verdict() -> None:
    samples = _samples(lambda x: x, -10.0, 1.0, count=11)
    assert matches_samples(_read("sqrt(x + 4)^2 - 4"), samples, up_to_constant=False) is True
    assert matches_samples(_read("ln x"), samples, up_to_constant=True) is None
    assert matches_samples(_read("e^(1000 x^2)"), samples, up_to_constant=False) is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "+ C",
        "x y",
        "x + y",
        "banana",
        "the answer is x",
        "2 3",
        "x 2",
        "10,739",
        "x +",
        "(x",
        "x)",
        "|x",
        "x = ",
        "sin",
        "ln -x",
        "sin^x x",
        "sin^-2 x",
        "sec^-1 x",
        "sin^(2 x",
        "e^2x",
        "e^-2x",
        "1/2x",
        "1/2 ln x",
        "1/x(x+1)",
        "1/2pi",
        "1/sin x cos x",
        "x/2 (x + 1)",
        "1/2√x",
        "x!",
        "x_1",
        "log_2 x",
        "x.real",
        "__import__('os')",
    ],
)
def test_unreadable_text_returns_none(text: str) -> None:
    assert read_expression(text, "x") is None


@pytest.mark.parametrize(
    ("text", "value", "unit"),
    [
        ("pi/16", math.pi / 16, ""),
        ("π/16.", math.pi / 16, ""),
        ("I = (1/8)(pi/2) = pi/16", math.pi / 16, ""),
        ("I ≈ 1/ln 2", 1 / math.log(2), ""),
        ("1/log(2)", 1 / math.log(2), ""),
        ("sqrt(392.4)", math.sqrt(392.4), ""),
        ("√392.4 m/s", math.sqrt(392.4), "m/s"),
        ("v2 = sqrt(392.4) meters per second", math.sqrt(392.4), "meters per second"),
        ("sqrt(392.4) ft/s", math.sqrt(392.4), "ft/s"),
        ("100 ln 2 %", 100 * math.log(2), "%"),
        ("100 ln(2)%", 100 * math.log(2), "%"),
        (r"$\frac{\pi}{16}$", math.pi / 16, ""),
    ],
)
def test_constant_reader_reads_closed_forms(text: str, value: float, unit: str) -> None:
    found = read_constant(text)
    assert found is not None, text
    assert float(found[0]) == pytest.approx(value)
    assert found[1] == unit


@pytest.mark.parametrize(
    "text",
    [
        "I used pi and got 0.196",
        "1/2pi",
        "1/2 pi",
        "sqrt(2)/2 pi",
        "sqrt(2)/2 e",
        "pi is what I used",
        "pi is about 3.14",
        "using e^x, so 4",
        "so the area is pi times r squared",
        "I = pi/16 is my answer",
        # Plain numbers and arithmetic belong to the number reader, with their precision.
        "162555 Pa",
        "2/3",
        "1.63e+5",
        "200000 + 500*(4 - 16)",
        "pi/0",
        "ln(-1)",
        "1e308 pi",
        "",
    ],
)
def test_constant_reader_ignores_prose_mentions_of_pi(text: str) -> None:
    assert read_constant(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "(" * 5000 + "x" + ")" * 5000,
        "(" * 100 + "x" + ")" * 100,
        "-" * 200 + "x",
        "√" * 200 + "x",
        "x+" * 100_000 + "x",
        "x " * 250,
        "x" * 301,
    ],
)
def test_reader_is_bounded_on_hostile_input(text: str) -> None:
    started = time.perf_counter()
    fn = read_expression(text, "x")
    assert fn is None or _value(fn, 1.0) is not None
    assert read_constant("pi " + text) is None or len(text) < 600
    assert time.perf_counter() - started < 1.0


@pytest.mark.parametrize("text", ["9^9^9", "x^9^9^9", "pi^9^9^9", "e^(10^9 x)", "2^100000"])
def test_reader_is_bounded_on_huge_exponents(text: str) -> None:
    started = time.perf_counter()
    assert _value(_read(text), 2.0) is None
    assert read_constant(text) is None
    assert time.perf_counter() - started < 1.0


_PIECES = [*"x e0129.+-*/^()|=√π%$ \\{}", "pi", "sin", "ln", "sqrt", "frac", "abs", "m/s"]


@given(text=st.one_of(st.text(), st.lists(st.sampled_from(_PIECES), max_size=40).map("".join)))
def test_any_text_is_read_or_refused_without_raising(text: str) -> None:
    fn = read_expression(text, "x")
    if fn is not None:
        _value(fn, 0.0)
        _value(fn, -2.5)
    read_constant(text)


def test_a_latex_fraction_keeps_its_own_brackets() -> None:
    """A frac then x is (1/2)x, unlike the typed "1/2x", which has two meanings."""
    fn = _read(r"\frac{1}{2}x")
    assert fn(3.0) == 1.5
