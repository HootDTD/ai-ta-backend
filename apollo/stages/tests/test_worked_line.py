"""Contracts 6.1: the worked line is printed from the validated tree, in written order."""

from __future__ import annotations

from collections.abc import Mapping
from fractions import Fraction

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from apollo.stages.safe_expr import ExpressionError, check_expression, evaluate_exact
from apollo.stages.worked_line import check_latex_name, render_latex, worked_line


def _line(
    source: str,
    values: Mapping[str, str],
    *,
    latex_names: Mapping[str, str] | None = None,
    symbol_latex: str = "y",
    value_text: str = "V",
    unit: str | None = None,
) -> str:
    return worked_line(
        check_expression(source, names=list(values)),
        symbol_latex=symbol_latex,
        latex_names=latex_names or {name: name for name in values},
        values={name: Fraction(text) for name, text in values.items()},
        value_text=value_text,
        unit=unit,
    )


def test_worked_line_keeps_written_order() -> None:
    trapezoid = _line(
        "(h/2)*(f0 + 2*f1 + 2*f2 + f3)",
        {"h": "0.25", "f0": "1", "f1": "0.8", "f2": "0.6667", "f3": "0.5"},
        latex_names={"h": "h", "f0": "f_0", "f1": "f_1", "f2": "f_2", "f3": "f_3"},
        symbol_latex="T",
        value_text="0.69703",
    )
    assert trapezoid == (
        r"T = \frac{h}{2} \cdot \left(f_0 + 2 \cdot f_1 + 2 \cdot f_2 + f_3\right)"
        r" = \frac{0.25}{2} \cdot \left(1 + 2 \cdot 0.8 + 2 \cdot 0.6667 + 0.5\right)"
        r" = 0.69703"
    )

    bernoulli = _line(
        "P1 + rho*(v1**2 - v2**2)/2",
        {"P1": "200000", "rho": "1000", "v1": "2", "v2": "4"},
        latex_names={"P1": "P_1", "rho": r"\rho", "v1": "v_1", "v2": "v_2"},
        symbol_latex="P_2",
        value_text="194000",
        unit="Pa",
    )
    assert bernoulli == (
        r"P_2 = P_1 + \frac{\rho \cdot \left(v_1^{2} - v_2^{2}\right)}{2}"
        r" = 200000 + \frac{1000 \cdot \left(2^{2} - 4^{2}\right)}{2}"
        r" = 194000\ \mathrm{Pa}"
    )

    growth = _line(
        "(Y2 - Y1)/Y1*100",
        {"Y2": "3013.39", "Y1": "2859.5"},
        latex_names={"Y2": "Y_2", "Y1": "Y_1"},
        symbol_latex="g",
        value_text="5.38171",
        unit="%",
    )
    assert growth == (
        r"g = \frac{Y_2 - Y_1}{Y_1} \cdot 100"
        r" = \frac{3013.39 - 2859.5}{2859.5} \cdot 100"
        r" = 5.38171\%"
    )


@pytest.mark.parametrize(
    ("source", "substituted"),
    [
        ("b - a", r"2 - \left(-3\right)"),
        ("b + a", r"2 + \left(-3\right)"),
        ("a - b", r"-3 - 2"),
        ("a*b", r"\left(-3\right) \cdot 2"),
        ("b*a", r"2 \cdot \left(-3\right)"),
        ("a**2", r"\left(-3\right)^{2}"),
        ("-a", r"-\left(-3\right)"),
        ("a/b", r"\frac{-3}{2}"),
        ("sqrt(b - a)", r"\sqrt{2 - \left(-3\right)}"),
        ("b - (a + b)", r"2 - \left(-3 + 2\right)"),
        ("(a + b)**2", r"\left(-3 + 2\right)^{2}"),
    ],
)
def test_worked_line_brackets_negative_values(source: str, substituted: str) -> None:
    values = {name: text for name, text in {"a": "-3", "b": "2"}.items() if name in source}

    assert _line(source, values).split(" = ")[2] == substituted


def test_powers_and_roots_stay_unambiguous() -> None:
    assert _line("(a**2)**3", {"a": "2"}).split(" = ")[1] == r"\left(a^{2}\right)^{3}"
    assert _line("(a/2)**2", {"a": "2"}).split(" = ")[1] == r"\left(\frac{a}{2}\right)^{2}"
    primed = _line("a**2", {"a": "2"}, latex_names={"a": "x'"})
    assert primed.split(" = ")[1] == "{x'}^{2}"


_NAMES = ("a", "b", "c")
_LEAVES = st.sampled_from([*_NAMES, *_NAMES, "2", "7", "0.5", "100"])


def _combine(children: st.SearchStrategy[str]) -> st.SearchStrategy[str]:
    # Every operand is bracketed in the source, so any grouping can be drawn.
    return st.one_of(
        st.tuples(children, st.sampled_from("+-*/"), children).map(
            lambda t: f"({t[0]}) {t[1]} ({t[2]})"
        ),
        st.tuples(children, st.sampled_from("+-*/"), children).map(lambda t: " ".join(t)),
        children.map(lambda c: f"-({c})"),
        children.map(lambda c: f"-{c}"),
        st.tuples(children, st.sampled_from(["2", "3", "-1"])).map(lambda t: f"({t[0]})**{t[1]}"),
    )


# No zeros: a zero operand hides a wrong grouping.
_VALUES = st.integers(1, 9999) | st.integers(-9999, -1)


def _read(latex: str) -> str:
    """The rendered arithmetic as an expression again."""
    for old, new in (
        (r"\left(", "("),
        (r"\right)", ")"),
        (r"\cdot", "*"),
        (r"\frac", ""),
        ("}{", ")/("),
        ("{", "("),
        ("}", ")"),
        ("^", "**"),
    ):
        latex = latex.replace(old, new)
    return latex


@settings(max_examples=500, deadline=None)
@given(
    source=st.recursive(_LEAVES, _combine, max_leaves=6),
    hundredths=st.tuples(_VALUES, _VALUES, _VALUES),
)
@example(source="(a) - ((b) + (c))", hundredths=(100, 200, 300))
@example(source="(a) * ((b) - (c))", hundredths=(-100, 200, 300))
@example(source="((a) + (b)) * (c)", hundredths=(100, 200, 300))
@example(source="((a) / (b))**2", hundredths=(100, -200, 300))
def test_rendered_arithmetic_keeps_its_value(source: str, hundredths: tuple[int, int, int]) -> None:
    values = {name: Fraction(n, 100) for name, n in zip(_NAMES, hundredths, strict=True)}
    try:
        checked = check_expression(source, names=_NAMES)
        expected = evaluate_exact(checked, values)
    except ExpressionError:
        assume(False)

    line = worked_line(
        checked,
        symbol_latex="y",
        latex_names={name: name for name in _NAMES},
        values=values,
        value_text="V",
        unit=None,
    )

    for part in line.split(" = ")[1:-1]:
        # Exponent and size guards apply to the rendered text as to the source.
        again = check_expression(_read(part), names=_NAMES)
        assert evaluate_exact(again, values) == expected, (source, part)


@pytest.mark.parametrize(
    ("source", "rendered"),
    [
        ("limit(sin(x)/x, x, 0)", r"\lim_{x \to 0} \frac{\sin\left(x\right)}{x}"),
        ("limit(1/x + 1, x, oo)", r"\lim_{x \to \infty} \left(\frac{1}{x} + 1\right)"),
        ("integrate(k*x, x)", r"\int k \cdot x \, dx"),
        ("integrate(x**2 + k, (x, 0, k))", r"\int_{0}^{k} \left(x^{2} + k\right) \, dx"),
        ("diff(x*exp(k*x), x)", r"\frac{d}{dx}\left(x \cdot \exp\left(k \cdot x\right)\right)"),
        ("Sum(k*x, (x, 1, k))", r"\sum_{x=1}^{k} k \cdot x"),
        ("2*limit(x, x, k) + 1", r"2 \cdot \left(\lim_{x \to k} x\right) + 1"),
        ("Sum(x, (x, 1, 3)) + k", r"\left(\sum_{x=1}^{3} x\right) + k"),
        ("integrate(x, x)**2", r"\left(\int x \, dx\right)^{2}"),
    ],
)
def test_calculus_forms_are_rendered_with_their_bound_variable(source: str, rendered: str) -> None:
    checked = check_expression(source, names=["k"], bound=["x"])

    assert render_latex(checked, {"k": "k"}) == rendered
    substituted = worked_line(
        checked,
        symbol_latex="y",
        latex_names={"k": "k"},
        # A value for the bound variable must still never be put in.
        values={"k": Fraction(3), "x": Fraction(99)},
        value_text="V",
        unit=None,
    )
    assert "99" not in substituted


def test_functions_constants_and_large_numbers() -> None:
    checked = check_expression(
        "Abs(a) + floor(a) + ceiling(a) + Min(a, pi) + Max(a, 1e15) + log(a) + atan(a)",
        names=["a"],
    )

    assert render_latex(checked, {"a": "a"}) == (
        r"\left|a\right| + \left\lfloor a \right\rfloor + \left\lceil a \right\rceil"
        r" + \min\left(a, \pi\right) + \max\left(a, 1 \times 10^{15}\right)"
        r" + \ln\left(a\right) + \arctan\left(a\right)"
    )
    assert _line("n**2", {"n": "1e-9"}).split(" = ")[2] == r"\left(1 \times 10^{-9}\right)^{2}"
    assert _line("n", {"n": "2"}, value_text="1.5E+20").endswith(r"= 1.5 \times 10^{20}")


@pytest.mark.parametrize(
    ("unit", "shown"),
    [
        (None, "4"),
        ("", "4"),
        ("m/s^2", r"4\ \mathrm{m/s^{2}}"),
        ("m/s²", r"4\ \mathrm{m/s^{2}}"),
        ("billion dollars", r"4\ \mathrm{billion~dollars}"),
        ("$", r"\$4"),
        ("$/unit", r"\$4\ \mathrm{/unit}"),
        ("%", r"4\%"),
    ],
)
def test_units_are_printed_as_latex(unit: str | None, shown: str) -> None:
    assert _line("n", {"n": "2"}, value_text="4", unit=unit).split(" = ")[-1] == shown


@pytest.mark.parametrize(
    "text",
    ["x", "v_{1}", r"\rho", r"\Delta P", r"\bar{x}", r"P_{\text{out}}", "f'(x)", r"x^{\prime}"],
)
def test_latex_names_are_allowlisted(text: str) -> None:
    assert check_latex_name(text) is None


@pytest.mark.parametrize(
    "text",
    [
        "",
        "  ",
        r"\href{http://x}{y}",
        r"\url{x}",
        r"\htmlClass{a}{b}",
        r"\input{secret}",
        "$x$",
        "a & b",
        "x = 1",
        "<b>",
        "x\ny",
        r"x\\y",
        r"x\{",
        "x}{",
        "{x",
        "x_",
        "x^",
        "x" * 41,
    ],
)
def test_bad_latex_names_are_refused(text: str) -> None:
    assert check_latex_name(text) is not None


def test_a_refused_name_or_unit_never_reaches_a_rendered_line() -> None:
    bad = r"\href{x}{y}"
    checked = check_expression("n", names=["n"])

    with pytest.raises(ExpressionError, match="LaTeX"):
        render_latex(checked, {"n": bad})
    with pytest.raises(ExpressionError, match="LaTeX"):
        _line("n", {"n": "2"}, symbol_latex=bad)
    with pytest.raises(ExpressionError, match="unit"):
        _line("n", {"n": "2"}, unit=r"\input{x}")


def test_a_missing_value_is_an_error_not_a_blank() -> None:
    with pytest.raises(ExpressionError, match="no value"):
        worked_line(
            check_expression("n", names=["n"]),
            symbol_latex="y",
            latex_names={"n": "n"},
            values={},
            value_text="1",
            unit=None,
        )
