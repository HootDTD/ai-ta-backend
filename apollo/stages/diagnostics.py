"""The wrong answers a student is likely to reach, computed when the script is written.

A turn matches the student's number against these to name the slip. No SymPy:
every value comes from the ``safe_expr`` evaluator. A ``part`` names a symbol or
a term and never carries a number from the answer.
"""

from __future__ import annotations

from collections.abc import Collection, Iterator, Mapping
from decimal import Decimal, localcontext
from fractions import Fraction
from itertools import combinations
from typing import Literal

from apollo.stages.rounding import format_value
from apollo.stages.safe_expr import (
    CheckedExpression,
    ExpressionError,
    as_decimal,
    evaluate_exact,
    perturbations,
)
from apollo.stages.script_schema import Diagnostic
from apollo.stages.units import parse_unit

_MAX_DIAGNOSTICS = 40
_POWERS_OF_TEN = (-9, -6, -4, -3, -2, -1, 1, 2, 3, 4, 6, 9)
_SAME = Decimal("1e-9")

_Category = Literal["sign", "units", "wrong_input", "wrong_formula", "rounding", "other_step"]
_Values = Mapping[str, Decimal | Fraction]


def build_diagnostics(
    checked: CheckedExpression,
    *,
    expected: Decimal,
    unit: str | None,
    inputs: _Values,
    input_units: Mapping[str, str | None],
    derived_names: Collection[str],
    earlier_values: Mapping[str, Decimal],
) -> list[Diagnostic]:
    """At most 40 distinct wrong values, in the order of the categories below.

    ``inputs`` includes the results of earlier checks of the same step, and
    ``derived_names`` says which of them the student had to work out.
    ``earlier_values`` are the results of other steps and earlier checks.
    """
    with localcontext(prec=30):
        found: dict[tuple[str, str, str], Diagnostic] = {}
        for category, part, value in _candidates(
            checked, expected, unit, inputs, input_units, derived_names, earlier_values
        ):
            if abs(value - expected) <= _SAME * abs(expected):
                continue
            text = str(+value)
            found.setdefault(
                (category, part, text), Diagnostic(category=category, part=part, value=text)
            )
            if len(found) == _MAX_DIAGNOSTICS:
                break
        return list(found.values())


def _candidates(
    checked: CheckedExpression,
    expected: Decimal,
    unit: str | None,
    inputs: _Values,
    input_units: Mapping[str, str | None],
    derived_names: Collection[str],
    earlier_values: Mapping[str, Decimal],
) -> Iterator[tuple[_Category, str, Decimal]]:
    # Calculus needs SymPy to evaluate, so only slips in the result itself remain.
    names = [] if checked.uses_calculus else sorted(checked.names)

    def value_with(
        expression: CheckedExpression, changed: _Values
    ) -> Iterator[Decimal]:  # nothing where the slip makes the expression undefined
        try:
            value = evaluate_exact(expression, {**inputs, **changed})
        except ExpressionError:
            return
        yield as_decimal(value)

    yield "sign", "result", -expected
    for first, second in combinations(names, 2):
        if input_units.get(first) == input_units.get(second):
            swapped = {first: inputs[second], second: inputs[first]}
            for value in value_with(checked, swapped):
                yield "wrong_input", f"{first}, {second}", value
    if not checked.uses_calculus:
        for part, slipped in perturbations(checked):
            for value in value_with(slipped, {}):
                yield "wrong_formula", part, value
    for name in names:
        for other, replacement in earlier_values.items():
            if other != name:
                for value in value_with(checked, {name: replacement}):
                    yield "wrong_input", name, value
    percent = _is_percent(unit)
    for power in _POWERS_OF_TEN:
        # A factor of 100 on a percentage is the percent-or-fraction slip below.
        if not (percent and abs(power) == 2):
            yield "units", "result", expected.scaleb(power)
    if percent:
        yield "units", "percent", expected.scaleb(2)
        yield "units", "percent", expected.scaleb(-2)
    for name in names:
        if name in derived_names:
            rounded = Decimal(format_value(as_decimal(inputs[name]), 2))
            for value in value_with(checked, {name: rounded}):
                yield "rounding", name, value
    for other, value in earlier_values.items():
        yield "other_step", other, value


def _is_percent(unit: str | None) -> bool:
    written, percent = parse_unit(unit or ""), parse_unit("%")
    assert percent is not None
    return written is not None and (written.dims, written.scale) == (percent.dims, percent.scale)
