"""The one table of units a student or a step script may write.

A unit is a dimension vector over (m, kg, s, currency, K, mol) and an exact
scale to the base units. Symbols are case-sensitive (``mPa`` is not ``MPa``);
words are not.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from fractions import Fraction
from typing import cast

Dims = tuple[int, int, int, int, int, int]


@dataclass(frozen=True)
class Unit:
    dims: Dims
    scale: Fraction
    text: str


NO_DIMS: Dims = (0, 0, 0, 0, 0, 0)
_LENGTH: Dims = (1, 0, 0, 0, 0, 0)
_MASS: Dims = (0, 1, 0, 0, 0, 0)
_TIME: Dims = (0, 0, 1, 0, 0, 0)
CURRENCY_DIMS: Dims = (0, 0, 0, 1, 0, 0)
_TEMPERATURE: Dims = (0, 0, 0, 0, 1, 0)
_AMOUNT: Dims = (0, 0, 0, 0, 0, 1)
_FREQUENCY: Dims = (0, 0, -1, 0, 0, 0)
_SPEED: Dims = (1, 0, -1, 0, 0, 0)
_FORCE: Dims = (1, 1, -2, 0, 0, 0)
_PRESSURE: Dims = (-1, 1, -2, 0, 0, 0)
_ENERGY: Dims = (2, 1, -2, 0, 0, 0)
_POWER: Dims = (2, 1, -3, 0, 0, 0)
_VOLUME: Dims = (3, 0, 0, 0, 0, 0)

# US customary and other defined units, exact by definition.
_INCH = Fraction("0.0254")
_MILE = Fraction("1609.344")
_POUND_FORCE = Fraction("4.4482216152605")
_DAY = 86400
_YEAR = Fraction(_DAY * 1461, 4)

# (dimension, scale, case-sensitive symbols, words in any case)
_TABLE: tuple[tuple[Dims, Fraction | int, str, str], ...] = (
    (_LENGTH, 1, "m", "meter meters metre metres"),
    (_LENGTH, Fraction(1, 1000), "mm", "millimeter millimeters millimetre millimetres"),
    (_LENGTH, Fraction(1, 100), "cm", "centimeter centimeters centimetre centimetres"),
    (_LENGTH, 1000, "km", "kilometer kilometers kilometre kilometres"),
    (_LENGTH, _INCH, "", "inch inches"),
    (_LENGTH, 36 * _INCH, "yd yds", "yard yards"),
    (_LENGTH, _MILE, "mi", "mile miles"),
    (_MASS, 1, "kg", "kilogram kilograms"),
    (_MASS, Fraction(1, 1000), "g", "gram grams"),
    (_MASS, Fraction("0.45359237"), "lb lbs", ""),
    (_MASS, Fraction("0.028349523125"), "oz", "ounce ounces"),
    (_TIME, 1, "s", "sec secs second seconds"),
    (_TIME, Fraction(1, 1000), "ms", "millisecond milliseconds"),
    (_TIME, 60, "min", "mins minute minutes"),
    (_TIME, 3600, "h", "hr hrs hour hours"),
    (_TIME, _DAY, "", "day days"),
    (_TIME, 7 * _DAY, "", "week weeks"),
    (_TIME, _YEAR / 12, "", "month months"),
    (_TIME, _YEAR, "", "yr yrs year years"),
    (_FREQUENCY, 1, "Hz", "hertz"),
    (_FREQUENCY, 1000, "kHz", "kilohertz"),
    (_SPEED, Fraction(1000, 3600), "", "kph"),
    (_SPEED, Fraction(1852, 3600), "", "knot knots"),
    (_FORCE, 1, "N", "newton newtons"),
    (_FORCE, 1000, "kN", "kilonewton kilonewtons"),
    (_FORCE, _POUND_FORCE, "lbf", ""),
    (_PRESSURE, 1, "Pa", "pascal pascals"),
    (_PRESSURE, 100, "hPa", "hectopascal hectopascals"),
    (_PRESSURE, 1000, "kPa", "kilopascal kilopascals"),
    (_PRESSURE, 10**6, "MPa", "megapascal megapascals"),
    (_PRESSURE, 10**5, "", "bar bars"),
    (_PRESSURE, 101325, "", "atm"),
    (_PRESSURE, Fraction("133.322387415"), "mmHg", "mmhg"),
    (_PRESSURE, Fraction(101325, 760), "", "torr"),
    (_ENERGY, 1, "J", "joule joules"),
    (_ENERGY, 1000, "kJ", "kilojoule kilojoules"),
    (_ENERGY, 10**6, "MJ", "megajoule megajoules"),
    (_ENERGY, Fraction("4.184"), "cal", ""),
    (_ENERGY, 4184, "kcal", "kilocalorie kilocalories"),
    (_ENERGY, 3_600_000, "kWh", "kwh"),
    (_ENERGY, Fraction("1.602176634e-19"), "eV", "electronvolt electronvolts"),
    (_POWER, 1, "W", "watt watts"),
    (_POWER, 1000, "kW", "kilowatt kilowatts"),
    (_POWER, 10**6, "MW", "megawatt megawatts"),
    (_VOLUME, Fraction(1, 1000), "L l", "liter liters litre litres"),
    (_VOLUME, Fraction(1, 10**6), "mL ml", "milliliter milliliters millilitre millilitres"),
    (_VOLUME, 231 * _INCH**3, "gal", "gallon gallons"),
    (_TEMPERATURE, 1, "K", "kelvin kelvins"),
    (_AMOUNT, 1, "mol", "mole moles"),
    (_AMOUNT, 1000, "kmol", ""),
    (CURRENCY_DIMS, 1, "$", "usd dollar dollars"),
    (CURRENCY_DIMS, Fraction(1, 100), "", "cent cents"),
    (NO_DIMS, 10**3, "", "thousand"),
    (NO_DIMS, 10**6, "", "million"),
    (NO_DIMS, 10**9, "", "billion bn"),
    (NO_DIMS, 10**12, "", "trillion"),
    (NO_DIMS, Fraction(1, 100), "%", "percent"),
    (NO_DIMS, 1, "°", "deg degree degrees rad radian radians"),
)


_SYMBOLS = {
    spelling: (dims, Fraction(scale))
    for dims, scale, symbols, _ in _TABLE
    for spelling in symbols.split()
}
_WORDS = {
    spelling: (dims, Fraction(scale))
    for dims, scale, _, words in _TABLE
    for spelling in words.split()
}

KNOWN_UNIT_TEXTS: tuple[str, ...] = (
    *("m", "mm", "cm", "km", "m^2", "m^3", "L", "mL"),
    *("kg", "g", "kg/m^3", "K"),
    *("s", "min", "h", "day", "week", "month", "year"),
    *("m/s", "m/s^2", "m^3/s"),
    *("N", "kN", "Pa", "kPa", "hPa", "MPa", "bar", "atm", "N/m^2"),
    *("J", "kJ", "W", "kW"),
    *("$", "dollars", "million dollars", "billion dollars", "trillion dollars"),
    *("%", "deg", "rad"),
)

# Words that carry a unit on into the next one.
UNIT_CONNECTORS = frozenset("per a an each every over square cubic sq cu".split())
_JOINED_WORDS = re.compile(r"(?<![A-Za-z])([A-Za-z]+)([.-])(?=([A-Za-z]+))")


def scales_of(dims: Dims) -> set[Fraction]:
    """The scale of every table unit of this dimension."""
    return {Fraction(scale) for dimension, scale, _, _ in _TABLE if dimension == dims}


def is_unit_word(word: str) -> bool:
    return word in _SYMBOLS or word.lower() in _WORDS


def join_unit_words(text: str) -> str:
    """``"N.m"`` and ``"meters-per-second"`` spelled the way the table reads them.

    Same length as ``text``, so positions still point into the original.
    """

    def joined(match: re.Match[str]) -> str:
        left, right = match[1], match[3]
        parts = [
            is_unit_word(word) or word.lower() in UNIT_CONNECTORS | {"squared", "cubed"}
            for word in (left, right)
        ]
        if not all(parts):
            return match[0]
        return left + ("*" if is_unit_word(left) and is_unit_word(right) else " ")

    return _JOINED_WORDS.sub(joined, text)


_TOKEN = re.compile(r"(?P<word>[A-Za-z$%°]+)|(?P<power>\^-?\d|-?\d)|(?P<op>[*/])|(?P<gap>\s+)")


def _powered(match: re.Match[str]) -> str:
    return f"{match[2]}^{2 if match[1].lower() == 'square' else 3}"


def parse_unit(text: str) -> Unit | None:
    """``'kg/m^3'``, ``'meters per second'``, ``'billion dollars'``, ``'%'``.

    Everything after a ``/`` is in the denominator. Returns ``None`` for any
    text the table cannot read in full.
    """
    # numparse imports this module, so its normaliser is imported here.
    from apollo.stages.numparse import normalise

    expression = join_unit_words(normalise(text).strip().rstrip(".,;:!?"))
    expression = re.sub(
        r"\b(square|cubic)\s+([A-Za-z]+)", _powered, expression, flags=re.IGNORECASE
    )
    expression = re.sub(r"\bper\s+cent\b", "percent", expression, flags=re.IGNORECASE)
    expression = re.sub(r"\bper\b", "/", expression, flags=re.IGNORECASE)
    expression = re.sub(r"\s*\bsquared\b", "^2", expression, flags=re.IGNORECASE)
    expression = re.sub(r"\s*\bcubed\b", "^3", expression, flags=re.IGNORECASE)
    expression = re.sub(r"\^\((-?\d)\)", r"^\1", expression)
    expression = re.sub(r"^\(([^()]*)\)$", r"\1", expression)
    expression = re.sub(r"/\s*\(([^()]*)\)$", r"/\1", expression)

    factors: list[tuple[Dims, Fraction, int]] = []
    sign = 1
    position = 0
    powerable = operator = gap = False
    last_word = ""
    while position < len(expression):
        token = _TOKEN.match(expression, position)
        if token is None:
            return None
        position = token.end()
        if word := token["word"]:
            found = _SYMBOLS.get(word) or _WORDS.get(word.lower())
            if found is None:
                return None
            factors.append((*found, sign))
            last_word = word
            powerable, operator = True, False
        elif power := token["power"]:
            # A bare digit is a power only when it is glued to the unit: "m2".
            if not powerable or (gap and not power.startswith("^")):
                return None
            exponent = int(power.lstrip("^"))
            # "ms^-1" is written for m/s as often as for "per millisecond".
            if exponent < 0 and last_word == "ms":
                return None
            dims, scale, direction = factors[-1]
            factors[-1] = (dims, scale, direction * exponent)
            powerable = False
        elif mark := token["op"]:
            if operator or (mark == "*" and not factors):
                return None
            if mark == "/":
                sign = -1
            powerable, operator = False, True
        gap = token["gap"] is not None
    if not factors or operator:
        return None

    total = [0] * len(NO_DIMS)
    combined = Fraction(1)
    for dims, scale, power_of in factors:
        for index, exponent in enumerate(dims):
            total[index] += exponent * power_of
        combined *= scale**power_of
    return Unit(cast(Dims, tuple(total)), combined, text.strip())


def conversion_factor(from_unit: Unit, to_unit: Unit) -> Fraction | None:
    """How many ``to_unit`` one ``from_unit`` is, or ``None`` across dimensions."""
    if from_unit.dims != to_unit.dims:
        return None
    return from_unit.scale / to_unit.scale
