"""Contracts 6.1 'Diagnostics': the slips a wrong number can be explained by.

The numbers are the ones measured in critique/script_sympy diagnose.out.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from decimal import Decimal

from hypothesis import given, settings
from hypothesis import strategies as st

from apollo.stages.diagnostics import build_diagnostics
from apollo.stages.safe_expr import check_expression, evaluate_exact
from apollo.stages.script_schema import Diagnostic

_ORDER = ("sign", "wrong_input", "wrong_formula", "units", "rounding", "other_step")


def _build(
    source: str,
    inputs: Mapping[str, str],
    *,
    units: Mapping[str, str | None] | None = None,
    unit: str | None = None,
    derived: Collection[str] = (),
    earlier: Mapping[str, str] | None = None,
    bound: Collection[str] = (),
    expected: str | None = None,
) -> tuple[Decimal, list[Diagnostic]]:
    checked = check_expression(source, names=list(inputs), bound=bound)
    values = {name: Decimal(value) for name, value in inputs.items()}
    if expected is None:
        exact_value = evaluate_exact(checked, values)
        numerator, denominator = exact_value.as_integer_ratio()
        answer = Decimal(numerator) / Decimal(denominator)
    else:
        answer = Decimal(expected)
    return answer, build_diagnostics(
        checked,
        expected=answer,
        unit=unit,
        inputs=values,
        input_units=units or {},
        derived_names=derived,
        earlier_values={name: Decimal(value) for name, value in (earlier or {}).items()},
    )


def _matching(diagnostics: list[Diagnostic], number: str) -> set[tuple[str, str]]:
    """(category, part) of every entry within half a unit of ``number``'s last digit."""
    written = Decimal(number)
    half = Decimal(5).scaleb(int(written.as_tuple().exponent) - 1)
    return {(d.category, d.part) for d in diagnostics if abs(Decimal(d.value) - written) <= half}


def test_each_category_is_generated() -> None:
    _, pipe = _build(
        "P1 + rho*(v1**2 - v2**2)/2 + rho*g*(h1 - h2)",
        {"P1": "150000", "rho": "1000", "v1": "1.5", "v2": "6", "g": "9.81", "h1": "5", "h2": "2"},
        units={"v1": "m/s", "v2": "m/s", "h1": "m", "h2": "m", "P1": "Pa"},
        unit="Pa",
        derived={"v2"},
        earlier={"v2": "6"},
    )
    assert ("sign", "result") in _matching(pipe, "-162555")
    assert ("wrong_formula", "v1") in _matching(pipe, "162180")
    assert ("wrong_input", "h1, h2") in _matching(pipe, "103695")
    assert ("wrong_input", "v1, v2") in _matching(pipe, "196305")
    assert "wrong_formula" in {category for category, _ in _matching(pipe, "145680")}
    assert ("units", "result") in _matching(pipe, "162.555")
    assert ("other_step", "v2") in _matching(pipe, "6")

    _, growth = _build(
        "change/g1*100",
        {"change": "10739", "g1": "2859.5"},
        units={"change": "billion dollars", "g1": "billion dollars"},
        unit="%",
        derived={"change"},
        earlier={"change": "10739"},
    )
    assert ("sign", "result") in _matching(growth, "-375.56")
    assert ("wrong_input", "change, g1") in _matching(growth, "26.63")
    assert ("units", "percent") in _matching(growth, "3.7556")
    assert ("units", "percent") in _matching(growth, "37555.5")
    assert ("rounding", "change") in _matching(growth, "384.68")
    assert ("other_step", "change") in _matching(growth, "10739")
    assert [d.category for d in growth] == sorted((d.category for d in growth), key=_ORDER.index)


def test_input_replaced_by_another_steps_value() -> None:
    _, built = _build("A1*v1", {"A1": "0.02", "v1": "3"}, earlier={"Q": "0.5"})

    assert ("wrong_input", "A1") in _matching(built, "1.5")
    assert ("wrong_input", "v1") in _matching(built, "0.01")


def test_same_step_results_get_rounding_diagnostics() -> None:
    inputs = {"h": "0.25", "f1": "0.8", "f2": "0.6666666667", "f3": "0.5714285714"}
    _, built = _build("h*(f1 + f2 + f3)", inputs, derived={"f2", "f3"})

    rounding = {d.part: Decimal(d.value) for d in built if d.category == "rounding"}

    assert rounding == {"f2": Decimal("0.51035714285"), "f3": Decimal("0.509166666675")}


def test_percent_entries_only_for_a_percentage() -> None:
    _, built = _build("a*b", {"a": "3", "b": "7"}, unit="Pa")

    assert not [d for d in built if d.part == "percent"]


def test_calculus_expression_gets_value_level_entries_only() -> None:
    _, built = _build(
        "integrate(c*x**2, (x, 0, k))",
        {"c": "1", "k": "3"},
        bound={"x"},
        expected="9",
        derived={"k"},
        earlier={"k": "3"},
    )

    assert {d.category for d in built} == {"sign", "units", "other_step"}


def test_inexpressible_perturbations_are_skipped() -> None:
    _, built = _build("a/(b - c)", {"a": "1", "b": "3", "c": "2"}, earlier={"d": "2"})

    assert built


_NUMBERS = st.decimals(min_value=-1000, max_value=1000, places=3).map(str)


@given(numbers=st.lists(_NUMBERS, min_size=8, max_size=8), earlier=_NUMBERS)
@settings(max_examples=60, deadline=None)
def test_diagnostics_are_capped_and_never_equal_the_expected_value(
    numbers: list[str], earlier: str
) -> None:
    names = [f"a{index}" for index in range(8)]
    expected, built = _build(
        " + ".join(f"{index + 1}*{name}**2" for index, name in enumerate(names)),
        dict(zip(names, numbers, strict=True)),
        derived=names,
        earlier={"w": earlier, "z": "17"},
    )

    assert len(built) <= 40
    assert len({(d.category, d.part, d.value) for d in built}) == len(built)
    for diagnostic in built:
        gap = abs(Decimal(diagnostic.value) - expected)
        assert gap > Decimal("1e-9") * abs(expected)
