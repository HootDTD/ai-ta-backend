"""The unit table: what a student's unit text means and what converts to what."""

from __future__ import annotations

from fractions import Fraction

import pytest

from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.numparse import find_numbers
from apollo.stages.tests.test_numeric_verdict import _check
from apollo.stages.units import KNOWN_UNIT_TEXTS, Unit, conversion_factor, parse_unit


def _unit(text: str) -> Unit:
    unit = parse_unit(text)
    assert unit is not None, text
    return unit


@pytest.mark.parametrize(
    "spellings",
    [
        ("m/s", "m s^-1", "m*s^-1", "m·s⁻¹", "meters per second", "Metres per Second", "s^{-1} m"),
        ("m^2", "m2", "m²", "meters squared", "m^(2)"),
        ("m^3/s", "m3/s", "m³ s⁻¹", "meters cubed per second"),
        ("kg/m^3", "kg m^-3", "kg/m³", "kilograms per meter cubed"),
        ("Pa", "N/m^2", "N m^-2", "pascals", "kg/(m s^2)", "J/m^3"),
        ("kPa", "kilopascals", "kN/m^2"),
        ("$", "USD", "usd", "dollar", "Dollars"),
        ("billion dollars", "bn $", "$ billion", "Billion USD"),
        ("%", "percent", "Percent"),
        ("L", "liters", "litre", "l"),
        ("h", "hr", "hour", "hours"),
        ("year", "years", "yr"),
        ("deg", "degrees", "°"),
    ],
)
def test_equivalent_spellings_parse_to_the_same_unit(spellings: tuple[str, ...]) -> None:
    """Rule 10: a right unit is right however it is spelled."""
    first = _unit(spellings[0])
    for spelling in spellings[1:]:
        other = _unit(spelling)
        assert (other.dims, other.scale) == (first.dims, first.scale), spelling


@pytest.mark.parametrize(
    ("source", "target", "factor"),
    [
        ("kPa", "Pa", Fraction(1000)),
        ("MPa", "Pa", Fraction(10**6)),
        ("bar", "kPa", Fraction(100)),
        ("atm", "Pa", Fraction(101325)),
        ("km/h", "m/s", Fraction(5, 18)),
        ("trillion dollars", "billion dollars", Fraction(1000)),
        ("%", "percent", Fraction(1)),
        ("month", "year", Fraction(1, 12)),
        ("week", "day", Fraction(7)),
        ("mL", "L", Fraction(1, 1000)),
    ],
)
def test_same_dimension_converts_by_an_exact_factor(
    source: str, target: str, factor: Fraction
) -> None:
    """A right answer written in another unit of the same dimension stays right."""
    assert conversion_factor(_unit(source), _unit(target)) == factor


@pytest.mark.parametrize(
    ("source", "target"),
    [("Pa", "m/s"), ("m", "m^2"), ("$", "%"), ("K", "s"), ("J", "W"), ("m/s", "m/s^2")],
)
def test_dimension_mismatch_has_no_conversion(source: str, target: str) -> None:
    """Wrong units are never converted into right ones."""
    assert conversion_factor(_unit(source), _unit(target)) is None


def test_known_unit_texts_all_parse() -> None:
    """The authoring prompt only offers units the reader understands."""
    assert len(set(KNOWN_UNIT_TEXTS)) == len(KNOWN_UNIT_TEXTS) > 20
    for text in KNOWN_UNIT_TEXTS:
        assert _unit(text).text == text


@pytest.mark.parametrize(
    "text",
    [
        "ft",
        "ft/s",
        "feet",
        "psi",
        "mph",
        "°C",
        "C",
        "units",
        "terms",
        "because",
        "mPa",
        "pa",
        "M",
        "m/",
        "m//s",
        "/",
        "",
        "  ",
        "2",
        "m^99",
        "m + s",
        "(m)(s)",
    ],
)
def test_ft_and_unknown_words_are_not_units(text: str) -> None:
    """An unreadable unit is reported as unknown, never guessed."""
    assert parse_unit(text) is None


def test_milliseconds_to_a_negative_power_has_two_meanings() -> None:
    """Courses write ms^-1 for m/s; "/ms" is unambiguously per millisecond."""
    assert parse_unit("ms^-1") is None
    assert parse_unit("ms-1") is None
    assert parse_unit("/ms") is not None


@pytest.mark.parametrize(
    ("source", "base", "factor"),
    [
        ("inch", "m", "0.0254"),
        ("inches", "m", "0.0254"),
        ("yd", "m", "0.9144"),
        ("yards", "m", "0.9144"),
        ("mi", "m", "1609.344"),
        ("miles", "m", "1609.344"),
        ("lb", "kg", "0.45359237"),
        ("lbs", "kg", "0.45359237"),
        ("lbf", "N", "4.4482216152605"),
        ("oz", "kg", "0.028349523125"),
        ("ounces", "kg", "0.028349523125"),
        ("mmHg", "Pa", "133.322387415"),
        ("torr", "Pa", "20265/152"),
        ("Torr", "Pa", "20265/152"),
        ("kph", "m/s", "5/18"),
        ("knots", "m/s", "463/900"),
        ("gal", "L", "3.785411784"),
        ("gallons", "m^3", "0.003785411784"),
        ("Hz", "/s", "1"),
        ("kHz", "Hz", "1000"),
        ("hertz", "Hz", "1"),
        ("kmol", "mol", "1000"),
        ("moles", "mol", "1"),
        ("mol/L", "mol/m^3", "1000"),
        ("cal", "J", "4.184"),
        ("kcal", "J", "4184"),
        ("kWh", "J", "3600000"),
        ("eV", "J", "0.0000000000000000001602176634"),
        ("cents", "$", "0.01"),
    ],
)
def test_common_course_units_convert_exactly(source: str, base: str, factor: str) -> None:
    """A right answer in a unit students write is converted by its exact definition."""
    assert conversion_factor(_unit(source), _unit(base)) == Fraction(factor)


def test_per_cent_is_a_percentage_not_a_price() -> None:
    """'per cent' must not read as one over the new cent unit."""
    assert _unit("per cent") == Unit(_unit("%").dims, _unit("%").scale, "per cent")


@pytest.mark.parametrize("text", ["12″", "12 ″", "12 inches"])
def test_the_double_prime_mark_after_a_number_is_inches(text: str) -> None:
    (number,) = find_numbers(text)
    assert number.unit is not None
    assert conversion_factor(number.unit, _unit("m")) == Fraction("0.0254")


def test_the_word_in_is_not_an_inch() -> None:
    """'194 in kPa' is a preposition, and still answers a kPa step."""
    assert parse_unit("in") is None
    assert judge_numeric("194 in kPa", _check("194", "kPa")).is_accepted


@pytest.mark.parametrize(
    ("text", "expected", "unit"),
    [
        ("65.0 kph", "18.0556", "m/s"),
        ("7.80 knots", "4.01267", "m/s"),
        ("3 inches", "0.0762", "m"),
        ("1450 mmHg", "193317", "Pa"),
    ],
)
def test_an_answer_in_a_newly_read_unit_is_judged_by_code(
    text: str, expected: str, unit: str
) -> None:
    """Rule 10: a right answer in another unit of the dimension is right."""
    assert judge_numeric(text, _check(expected, unit)).is_accepted
