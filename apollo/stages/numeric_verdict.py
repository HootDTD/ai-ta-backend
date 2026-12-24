"""The one place a student's number, or function, is judged against a script check.

Code only, and no SymPy. A verdict never carries an expected or diagnostic value,
so module B may pass it on to a prompt. Student text goes only to ``numparse``
and ``exprread``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Literal

from apollo.stages.exprread import matches_samples, read_constant, read_expression
from apollo.stages.numparse import (
    NumberReading,
    prepare,
    select_with_certainty,
    unit_after,
    unit_stops,
)
from apollo.stages.rounding import accept, is_too_coarse, written_sig_figs
from apollo.stages.safe_expr import (
    ExpressionError,
    as_decimal,
    check_expression,
    evaluate_exact,
)
from apollo.stages.script_schema import StoredNumericCheck, StoredSymbolicCheck
from apollo.stages.units import (
    CURRENCY_DIMS,
    NO_DIMS,
    Unit,
    conversion_factor,
    parse_unit,
    scales_of,
)

logger = logging.getLogger(__name__)

Outcome = Literal[
    "correct",
    "correct_rounded",
    "too_coarse",
    "unit_missing",
    "unit_unknown",
    "wrong_unit",
    "ambiguous",
    "early",
    "wrong",
    "no_number",
]
Cause = Literal[
    "sign", "units", "wrong_input", "wrong_formula", "rounding", "other_step", "unknown"
]
SymbolicVerdict = Literal["correct", "wrong", "unreadable"]

_ACCEPTED = frozenset({"correct", "correct_rounded", "unit_missing"})
_DIAGNOSIS_SIG_FIGS = 4
_EXACT_ALLOWANCE = Decimal("1e-9")
# One comma and three digits: "1,500" may be fifteen hundred or one and a half.
_COMMA_EITHER_WAY = re.compile(r"\D*[1-9]\d{0,2},\d{3}(?![\d.,])[^\d,]*")
# Scale words (thousand and up) are the only dimensionless units that do not say
# what kind of quantity was written, unlike a percent or an angle.
_SMALLEST_SCALE_WORD = 1000
# Powers of ten an SI prefix or a scale word can stand for. Not deca or deci:
# nobody writes them, and they would excuse a dropped digit.
_SCALE_POWERS = (-12, -9, -6, -4, -3, -2, 0, 2, 3, 4, 6, 9, 12)
_TIME_STEPS = (1, 60, 3600, 86400)

# A stretch of text that can be one closed form, and what tells it from a number.
_MARKER = r"(?<![A-Za-z])(?:pi|π|sqrt|ln|log|exp|arcsin|arccos|arctan|sin|cos|tan)(?![A-Za-z])|√"
_EXPRESSION_SPAN = re.compile(rf"(?:{_MARKER}|(?<![A-Za-z])e(?=\^)|[\d.\s+\-*/^()|])+")
# "using pi 0.196" names pi and then answers; it is not pi times 0.196.
_CONSTANT_THEN_NUMBER = re.compile(r"(?<![A-Za-z])(pi|π)(\s+)(?=[\d.])")


@dataclass(frozen=True)
class NumericVerdict:
    """``value`` is what the student wrote, in the check's unit."""

    outcome: Outcome
    rounded: bool = False
    cause: Cause | None = None
    part: str | None = None
    value: Decimal | None = None
    written: str = ""
    unit: str | None = None
    matched_symbol: str | None = None
    carried: tuple[str, ...] = ()

    @property
    def is_accepted(self) -> bool:
        return self.outcome in _ACCEPTED

    @property
    def is_miss(self) -> bool:
        return self.outcome in ("wrong", "wrong_unit")


@dataclass(frozen=True)
class _Target:
    value: Decimal
    tol: Decimal
    integer: bool
    unit: Unit | None


@dataclass(frozen=True)
class _Match:
    outcome: Outcome
    value: Decimal | None
    rounded: bool = False


def judge_numeric(
    message: str,
    check: StoredNumericCheck,
    *,
    inputs: Mapping[str, Decimal] | None = None,
    reported: Mapping[str, Decimal] | None = None,
    later: Sequence[StoredNumericCheck] = (),
) -> NumericVerdict:
    """What ``message`` amounts to as an answer to ``check``.

    ``inputs`` is ``script_schema.evaluation_inputs(step, check_index)``.
    ``reported`` holds the student's own values by check symbol, from earlier
    steps and from earlier checks of the same step, including ones read from
    this same message. ``later`` are the checks not reached yet.
    """
    with localcontext(prec=50):
        verdict = _judge(message, check, inputs or {}, reported or {}, later)
    logger.info("numeric verdict symbol=%s outcome=%s", check.symbol, verdict.outcome)
    return verdict


def judge_symbolic(message: str, check: StoredSymbolicCheck) -> SymbolicVerdict:
    """The student's function against the stored samples; unreadable is never wrong."""
    function = read_expression(message, check.variable)
    if function is None:
        return "unreadable"
    samples = [(float(sample.x), Decimal(sample.value)) for sample in check.samples]
    matched = matches_samples(function, samples, up_to_constant=check.up_to_constant)
    if matched is None:
        return "unreadable"
    return "correct" if matched else "wrong"


def _judge(
    message: str,
    check: StoredNumericCheck,
    inputs: Mapping[str, Decimal],
    reported: Mapping[str, Decimal],
    later: Sequence[StoredNumericCheck],
) -> NumericVerdict:
    number, numbers, certain = _answer(message, check.symbol)
    if number is None:
        return NumericVerdict("no_number")
    target = _target(check)
    verdict = _decide(number, numbers, check, target, inputs, reported, later)
    return _only_if_understood(verdict, number, numbers, target, certain)


def _only_if_understood(
    verdict: NumericVerdict,
    number: NumberReading,
    numbers: tuple[NumberReading, ...],
    target: _Target,
    certain: bool,
) -> NumericVerdict:
    """The one gate on a miss (``wrong``, ``wrong_unit``), which costs the student a try.

    It stands only when the answer was fully understood: the whole unit was
    read, it is certain which number answers, and no other reading of the
    message is right. Anything less is asked again.

    Scale-match gate: where the check has a unit, a number that rule 10 accepts
    at any other scale of that unit's dimension is asked again, whether or not a
    unit was read next to it. The one exception is a bare fraction where a
    percentage is asked, which stays a units miss.
    """
    if not verdict.is_miss:
        return verdict
    outcome: Outcome
    if (
        number.unit_unknown
        or (verdict.outcome == "wrong_unit" and number.unit_open)
        or _right_at_another_scale(verdict, number, target)
    ):
        outcome = "unit_unknown"
    elif not certain or _other_reading_holds(number, numbers, target):
        outcome = "ambiguous"
    else:
        return verdict
    return NumericVerdict(
        outcome,
        value=None if outcome == "unit_unknown" else verdict.value,
        written=verdict.written,
        unit=verdict.unit,
    )


def _right_at_another_scale(
    verdict: NumericVerdict, number: NumberReading, target: _Target
) -> bool:
    unit = target.unit
    if unit is None:
        return False
    if verdict.outcome == "wrong_unit" and number.unit is None and unit.dims == NO_DIMS:
        return False
    factors = {Fraction(10) ** power for power in _SCALE_POWERS}
    if unit.dims[2]:
        factors = {
            factor * ratio
            for factor in factors
            for step in _TIME_STEPS
            for ratio in (Fraction(step), Fraction(1, step))
        }
    factors |= {scale / unit.scale for scale in scales_of(unit.dims)}
    # The check's own scale is what the number was just judged against, or what
    # a fully read unit of another dimension ("4 kg") rightly misses.
    return any(
        (match := _fit(number, target, as_decimal(factor))) is not None
        and match.outcome != "too_coarse"
        for factor in factors - {Fraction(1)}
    )


def _other_reading_holds(
    number: NumberReading, numbers: tuple[NumberReading, ...], target: _Target
) -> bool:
    others = [n for n in numbers if n.start != number.start]
    if _COMMA_EITHER_WAY.fullmatch(number.raw):
        value, quantum = number.readings[0]
        others.append(replace(number, readings=((value.scaleb(-3), quantum.scaleb(-3)),)))
    return any(
        (match := _compare(other, target)) is not None and match.outcome != "wrong_unit"
        for other in others
    )


def _decide(
    number: NumberReading,
    numbers: tuple[NumberReading, ...],
    check: StoredNumericCheck,
    target: _Target,
    inputs: Mapping[str, Decimal],
    reported: Mapping[str, Decimal],
    later: Sequence[StoredNumericCheck],
) -> NumericVerdict:
    """What the number read says, before asking whether it was read well enough."""
    if match := _compare(number, target):
        return _verdict(number, match)

    if carried := _carried(check, inputs, reported):
        value, names = carried
        theirs = _Target(value, Decimal(0), target.integer, target.unit)
        if match := _compare(number, theirs):
            return _verdict(number, match, carried=names)

    value = _in_expected_unit(number, target)
    for other in later:
        if _accepted(number, _target(other)):
            return _verdict(number, _Match("early", value), matched_symbol=other.symbol)
    if any(_accepted(n, target) for n in numbers if n.start != number.start):
        return _verdict(number, _Match("ambiguous", value))
    cause, part = _diagnose(number, check, target)
    return _verdict(
        number,
        _Match("wrong", value),
        cause=cause,
        part=part,
        matched_symbol=part if cause == "other_step" else None,
    )


def _verdict(
    number: NumberReading,
    match: _Match,
    *,
    cause: Cause | None = None,
    part: str | None = None,
    matched_symbol: str | None = None,
    carried: tuple[str, ...] = (),
) -> NumericVerdict:
    return NumericVerdict(
        outcome=match.outcome,
        rounded=match.rounded,
        cause="units" if match.outcome == "wrong_unit" else cause,
        part=part,
        value=match.value,
        written=number.raw,
        unit=number.unit_text or None,
        matched_symbol=matched_symbol,
        carried=carried,
    )


def _answer(
    message: str, symbol: str
) -> tuple[NumberReading | None, tuple[NumberReading, ...], bool]:
    """(what to judge, every plain number, whether that choice is certain).

    A closed form wins over its own digits.
    """
    number, numbers, certain = select_with_certainty(message, symbol)
    if constant := read_constant(message):
        value, unit_text = constant
        unit = parse_unit(unit_text) if unit_text else None
        unknown = bool(unit_text) and unit is None
        return _closed_form(value, unit_text, unit, unknown), numbers, True
    if number is None:
        return None, numbers, False

    text = prepare(message)
    breaks = _CONSTANT_THEN_NUMBER.sub(lambda m: m[1] + ";" * len(m[2]), text)
    for span in _EXPRESSION_SPAN.finditer(breaks):
        if span.start() <= number.start < span.end() and re.search(_MARKER, span[0]):
            constant = read_constant(span[0])
            if constant is None:
                # Part of an expression nobody can read: its digits are not the answer.
                return None, numbers, False
            tail = text[span.end() :]
            unit_text, unit, unknown, used = unit_after(tail, False)
            # The expression's own digits are not rival answers.
            alone = all(span.start() <= n.start < span.end() for n in numbers)
            closed = _closed_form(constant[0], unit_text, unit, unknown)
            unit_open = used > 0 and not unit_stops(tail[used:])
            return replace(closed, unit_open=unit_open), numbers, certain or alone
    return number, numbers, certain


def _closed_form(value: Decimal, unit_text: str, unit: Unit | None, unknown: bool) -> NumberReading:
    """An exact value such as ``pi/16``; it has no place among the plain numbers."""
    return NumberReading(
        readings=((value, Decimal(0)),),
        raw=format(value, "f"),
        start=-1,
        end=-1,
        exact=True,
        percent=unit_text == "%",
        unit=unit,
        unit_text=unit_text,
        unit_unknown=unknown,
    )


def _target(check: StoredNumericCheck) -> _Target:
    unit = None
    if check.unit is not None:
        unit = parse_unit(check.unit)
        if unit is None:
            raise ValueError(f"the script unit {check.unit!r} is not in the units table")
    return _Target(
        value=Decimal(check.expected_value),
        tol=Decimal(check.tol_abs),
        integer=check.value_kind == "integer",
        unit=unit,
    )


def _factors(number: NumberReading, expected: Unit | None) -> tuple[tuple[Decimal, ...], bool]:
    """(what one written unit may be worth in the expected unit, unit left out).

    No factor means the written unit measures something else.
    """
    written = number.unit
    if expected is None:
        # Trailing words are ignored; a percent or a scale word still counts.
        if written and written.dims in (NO_DIMS, CURRENCY_DIMS):
            return (as_decimal(written.scale),), False
        return (Decimal(1),), False
    if written is None:
        return (Decimal(1),), True
    if (ratio := conversion_factor(written, expected)) is not None:
        return (as_decimal(ratio),), False
    if written.dims == NO_DIMS and written.scale >= _SMALLEST_SCALE_WORD:
        scales = [written.scale]
        if expected.dims == CURRENCY_DIMS:
            # "10739 billion" repeats the unit's scale word without the currency.
            scales.insert(0, written.scale / expected.scale)
        return tuple(as_decimal(scale) for scale in scales), True
    return (), False


def _fit(number: NumberReading, target: _Target, factor: Decimal) -> _Match | None:
    """``correct``, ``correct_rounded`` or ``too_coarse`` at this unit factor, else ``None``.

    Compared in the student's unit, so the written precision keeps its meaning.
    """
    coarse = None
    expected, tol = target.value / factor, target.tol / factor
    for written, quantum in number.readings:
        value = written * factor
        if target.integer:
            if value == target.value and written == written.to_integral_value():
                return _Match("correct", value)
        elif accept(expected, written, quantum, tol):
            rounded = abs(written - expected) > _EXACT_ALLOWANCE * abs(expected)
            if not is_too_coarse(expected, written, quantum):
                outcome: Outcome = "correct_rounded" if rounded else "correct"
                return _Match(outcome, value, rounded)
            coarse = _Match("too_coarse", value, rounded)
    return coarse


def _compare(number: NumberReading, target: _Target) -> _Match | None:
    """The outcome when the number is the target in some unit reading, else ``None``."""
    if target.unit is not None and number.unit_unknown:
        return _Match("unit_unknown", None)
    factors, missing = _factors(number, target.unit)
    coarse = None
    for factor in factors:
        if match := _fit(number, target, factor):
            if match.outcome == "too_coarse":
                coarse = match
            elif missing:
                return _Match("unit_missing", match.value, match.rounded)
            else:
                return match
    if coarse or target.unit is None:
        return coarse

    # The number as written, or a bare fraction where a percentage is asked.
    as_written = [Decimal(1)] if factors != (Decimal(1),) else []
    if missing and target.unit.dims == NO_DIMS and target.unit.scale != 1:
        as_written.append(as_decimal(1 / target.unit.scale))
    for factor in as_written:
        match = _fit(number, target, factor)
        if match and match.outcome != "too_coarse":
            return _Match("wrong_unit", number.readings[0][0], match.rounded)
    return None


def _accepted(number: NumberReading, target: _Target) -> bool:
    match = _compare(number, target)
    return match is not None and match.outcome in _ACCEPTED


def _factor(number: NumberReading, target: _Target) -> Decimal:
    factors, _ = _factors(number, target.unit)
    return factors[0] if factors else Decimal(1)


def _in_expected_unit(number: NumberReading, target: _Target) -> Decimal:
    return number.readings[0][0] * _factor(number, target)


def _carried(
    check: StoredNumericCheck, inputs: Mapping[str, Decimal], reported: Mapping[str, Decimal]
) -> tuple[Decimal, tuple[str, ...]] | None:
    """The expression over the student's own earlier values, and which of them differ."""
    if not inputs:
        return None
    checked = check_expression(check.expression, names=inputs, bound=check.bound)
    changed = tuple(sorted(n for n in checked.names if n in reported and reported[n] != inputs[n]))
    if checked.uses_calculus or not changed:
        return None
    try:
        value = evaluate_exact(checked, {**inputs, **{n: reported[n] for n in changed}})
    except ExpressionError as error:
        # Their value can make the expression undefined; then nothing was carried.
        logger.debug("carried values not evaluable symbol=%s: %s", check.symbol, error)
        return None
    if isinstance(value, Decimal):
        return value, changed
    return as_decimal(value), changed


def _diagnose(
    number: NumberReading, check: StoredNumericCheck, target: _Target
) -> tuple[Cause | None, str | None]:
    """The likely slip, only as far as every matching diagnostic agrees."""
    factor = _factor(number, target)
    matches = []
    for diagnostic in check.diagnostics:
        value = Decimal(diagnostic.value) / factor
        if any(
            written == value
            or (
                written_sig_figs(written, quantum) >= _DIAGNOSIS_SIG_FIGS
                and accept(value, written, quantum, Decimal(0))
            )
            for written, quantum in number.readings
        ):
            matches.append(diagnostic)
    if not matches:
        return None, None
    categories = {match.category for match in matches}
    parts = {match.part for match in matches}
    cause: Cause = categories.pop() if len(categories) == 1 else "unknown"
    return cause, parts.pop() if len(parts) == 1 else None
