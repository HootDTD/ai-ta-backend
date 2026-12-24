"""The unit table: what a student's unit text means and what converts to what."""

from __future__ import annotations

from fractions import Fraction

import pytest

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
