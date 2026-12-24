"""The free-text number reader: every number, its precision, and which one answers."""

from __future__ import annotations

import re
import time
from decimal import Decimal

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from apollo.stages.numparse import (
    NumberReading,
    find_numbers,
    normalise,
    select_answer,
    spelled,
)
from apollo.stages.units import parse_unit


def _only(text: str) -> NumberReading:
    numbers = find_numbers(text)
    assert len(numbers) == 1, (text, [n.raw for n in numbers])
    return numbers[0]


def _values(text: str) -> list[Decimal]:
    return [number.readings[0][0] for number in find_numbers(text)]


@pytest.mark.parametrize(
    ("text", "value", "quantum", "unit"),
    [
        ("162555 Pa", "162555", "1", "Pa"),
        ("162,555 Pa", "162555", "1", "Pa"),
        ("162 555 Pa", "162555", "1", "Pa"),
        ("162\u2009555 Pa", "162555", "1", "Pa"),
        ("162\u00a0555 Pa", "162555", "1", "Pa"),
        ("162{,}555 Pa", "162555", "1", "Pa"),
        ("$162{,}555$ Pa", "162555", "1", "Pa"),
        ("1,162,555.5", "1162555.5", "0.1", None),
        ("375,56 %", "375.56", "0.01", "%"),
        ("375.56 percent", "375.56", "0.01", "%"),
        (r"375.56\%", "375.56", "0.01", "%"),
        ("5 percentage points", "5", "1", "%"),
        ("1.63e5", "163000", "1000", None),
        ("1.63E+5 Pa", "163000", "1000", "Pa"),
        ("1.63 x 10^5", "163000", "1000", None),
        ("1.63 × 10⁵ Pa", "163000", "1000", "Pa"),
        (r"P_2 = 1.62555 \times 10^5 Pa", "162555", "1", "Pa"),
        (r"$1.62555 \cdot 10^{5}$ Pa", "162555", "1", "Pa"),
        ("1.63*10**5", "163000", "1000", None),
        ("3 x 10^-2", "0.03", "0.01", None),
        ("10^5 Pa", "100000", "100000", "Pa"),
        (".5", "0.5", "0.1", None),
        ("MRS=.5", "0.5", "0.1", None),
        ("-.5", "-0.5", "0.1", None),
        ("-$18", "-18", "1", "$"),
        ("$-18", "-18", "1", "$"),
        ("the change is -18", "-18", "1", None),
        ("\u221218", "-18", "1", None),
        ("$10.7 trillion", "10.7", "0.1", "trillion dollars"),
        ("10,739 billion dollars", "10739", "1", "billion dollars"),
        ("$10,739 billion", "10739", "1", "billion dollars"),
        ("10.739 trillion dollars", "10.739", "0.001", "trillion dollars"),
        ("$5 per hour", "5", "1", "$/h"),
        ("$5/unit", "5", "1", "$"),
        ("19.81 m/s", "19.81", "0.01", "m/s"),
        ("19.81 m s^-1", "19.81", "0.01", "m/s"),
        ("19.81 m s-1", "19.81", "0.01", "m/s"),
        ("19.81 meters per second", "19.81", "0.01", "m/s"),
        (r"$19.81\,\text{m/s}$", "19.81", "0.01", "m/s"),
        (r"19.81 \mathrm{m\,s^{-1}}", "19.81", "0.01", "m/s"),
        ("0.163 MPa.", "0.163", "0.001", "MPa"),
        ("30 degrees", "30", "1", "deg"),
        ("(4 m/s)", "4", "1", "m/s"),
        ("(h = 3 m/s)", "3", "1", "m/s"),
        ("(4 kg/m^3)", "4", "1", "kg/m^3"),
        ("4 kg/(m*s)", "4", "1", "kg/m/s"),
        ("(4 kg/(m*s))", "4", "1", "kg/m/s"),
    ],
)
def test_number_formats_are_read(text: str, value: str, quantum: str, unit: str | None) -> None:
    """Contracts 6.2: each written format gives the value, its precision and its unit."""
    number = _only(text)
    assert (Decimal(value), Decimal(quantum)) in number.readings
    assert not number.unit_unknown
    if unit is None:
        assert number.unit is None
        return
    expected = parse_unit(unit)
    assert expected is not None and number.unit is not None
    assert (number.unit.dims, number.unit.scale) == (expected.dims, expected.scale)


@pytest.mark.parametrize("text", [r"$\frac{1}{2}$", r"\dfrac{1}{2}", "1/2", "1 / 2.", "(1)/(2)"])
def test_integer_fraction_is_one_exact_number(text: str) -> None:
    """A fraction of integers is exact, not two numbers."""
    number = _only(text)
    assert number.readings == ((Decimal("0.5"), Decimal(0)),)
    assert number.exact


def test_negative_fraction_keeps_its_sign() -> None:
    """The sign in front of a LaTeX fraction belongs to the fraction."""
    assert _values(r"MRS is $-\frac{1}{2}$") == [Decimal("-0.5")]


@pytest.mark.parametrize(
    ("text", "values"),
    [
        ("TE = 12 - 30 = -18", ["12", "30", "-18"]),
        ("12-30", ["12", "30"]),
        ("x - 5", ["5"]),
        ("(a+b) -5", ["5"]),
        ("1, 2, 3", ["1", "2", "3"]),
        ("1,2,3", ["1", "2", "3"]),
    ],
)
def test_binary_minus_and_lists_are_not_signs_or_decimals(text: str, values: list[str]) -> None:
    """A minus between two terms is not a sign; a comma list is not a decimal."""
    assert _values(text) == [Decimal(v) for v in values]


@pytest.mark.parametrize(
    "text",
    [
        "v2 and x_1 and CO2 and v\u2082",
        "s^-1 and s^{-1} and x\u00b2 and e^(2x) and m^2",
        "the 1st, 2nd, 3rd and 4th steps",
        "MRS = MUx/MUy",
        "",
    ],
)
def test_symbols_and_exponents_are_not_numbers(text: str) -> None:
    """Digits that belong to a name, a power or an ordinal are not answers."""
    assert find_numbers(text) == ()
    assert select_answer(text, "v2") == (None, ())


@pytest.mark.parametrize(
    ("text", "readings"),
    [
        ("100", [("100", "1"), ("100", "10"), ("100", "100")]),
        ("163000", [("163000", "1"), ("163000", "10"), ("163000", "100"), ("163000", "1000")]),
        ("20e3", [("20000", "1000"), ("20000", "10000")]),
        ("0", [("0", "1")]),
        ("19.80", [("19.80", "0.01")]),
    ],
)
def test_trailing_zero_integer_offers_every_quantum(
    text: str, readings: list[tuple[str, str]]
) -> None:
    """Rule 10: trailing zeros may or may not be significant, so every precision is offered."""
    assert _only(text).readings == tuple((Decimal(v), Decimal(q)) for v, q in readings)


def test_space_grouping_offers_the_reading_without_the_leading_number() -> None:
    """'section 2 162 555 Pa' must not turn a right answer into two million."""
    values = [value for value, _ in _only("at section 2 162 555 Pa").readings]
    assert values[0] == Decimal("2162555")
    assert Decimal("162555") in values


@pytest.mark.parametrize(
    ("text", "unit_text"),
    [
        ("65.0 ft/s", "ft/s"),
        ("65.0 ft", "ft"),
        ("65 feet", "feet"),
        ("23 psi", "psi"),
        ("200 kpa", "kpa"),
        ("5 mPa", "mPa"),
        ("25 °C", "°C"),
        ("$5m", "m"),
        ("$10K", "K"),
    ],
)
def test_unit_the_table_cannot_read_is_flagged(text: str, unit_text: str) -> None:
    """An unreadable unit leads to a question, so it is flagged rather than dropped."""
    number = _only(text)
    assert number.unit_unknown and number.unit is None
    assert number.unit_text == unit_text


@pytest.mark.parametrize(
    "text",
    [
        "15 units",
        "13 subintervals",
        "4 terms",
        "3 because",
        "5 is it",
        "5 and",
        "7 so",
        "$18 is the tax",
        "5 per widget",
    ],
)
def test_ordinary_words_are_not_unknown_units(text: str) -> None:
    """Prose after a number does not make the unit unreadable."""
    assert not _only(text).unit_unknown


@pytest.mark.parametrize(
    ("text", "symbol", "chosen"),
    [
        # rule 1: after the last = in the clause starting at the last "<symbol> ="
        ("v2 = 4 + 0 = 4, and v1 = 2", "v2", "4"),
        ("v2 = 3; no, v2 = 4 m/s from h = 9", "v2", "4"),
        ("P2 = 200000 + 500*(4 - 16) = 194 000 Pa at point 2", "P2", "194000"),
        ("v_2 = 4 so h = 9", "v2", "4"),
        ("v\u2082 = 4 where h = 9", "v2", "4"),
        ("V2 ≈ 4 but h = 9", "v2", "4"),
        (r"$v_2^* = 4$ then h = 9", "v2", "4"),
        (r"$v_{2} = 4$. Also h = 9", "v2", "4"),
        ("x1 = 15 units of good 1", "x1", "15"),
        ("x1 = 15 units of good 1", None, "15"),
        # rule 2: after the last = anywhere
        ("so 3 * 4 = 12 for 2 goods", "v2", "12"),
        ("a = 1 and b = 2 of 7", None, "2"),
        # rule 3: the only number
        ("I get about 42 overall", "v2", "42"),
        # rule 4: the last number
        ("first 3 then 4", None, "4"),
        ("my v2 is 8 or maybe 9", "v2", "9"),
    ],
)
def test_answer_selection_rules(text: str, symbol: str | None, chosen: str) -> None:
    """Contracts 6.2: the number judged is picked by the four rules, in order."""
    selected, numbers = select_answer(text, symbol)
    assert selected is not None
    assert selected.readings[0][0] == Decimal(chosen)
    assert numbers == find_numbers(text)


def test_every_number_in_a_long_reply_is_returned() -> None:
    """Module B scans replies for leaked values, so none may be skipped."""
    text = "Start with 500 kg/m^3 and 4 m/s. Then 16 - 4 = 12, so 6,000 Pa, i.e. 6 kPa."
    assert _values(text) == [Decimal(v) for v in ("500", "4", "16", "4", "12", "6000", "6")]


def test_positions_point_into_the_normalised_text() -> None:
    """A caller can tell which number sits next to a symbol."""
    text = "v2 = 19.81 m/s"
    number = _only(text)
    assert normalise(text)[number.start : number.end] == number.raw == "19.81"


_STYLES = ("plain", "comma", "space", "thin", "latex", "decimal_comma", "e", "times", "super")
_SUPERSCRIPT = str.maketrans("0123456789-", "⁰¹²³⁴⁵⁶⁷⁸⁹⁻")


def _grouped(digits: str, separator: str) -> str:
    groups: list[str] = []
    while digits:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    return separator.join(groups)


@given(
    mantissa=st.integers(min_value=0, max_value=10**12),
    places=st.integers(min_value=0, max_value=6),
    exponent=st.integers(min_value=-9, max_value=9),
    negative=st.booleans(),
    style=st.sampled_from(_STYLES),
)
@settings(max_examples=400, deadline=None)
@example(mantissa=12345, places=4, exponent=0, negative=False, style="decimal_comma")
def test_written_decimal_round_trips(
    mantissa: int, places: int, exponent: int, negative: bool, style: str
) -> None:
    """Rule 10: what a student writes is read back with the same value and precision."""
    if style == "decimal_comma" and places in (0, 3):
        places = 2
    if style not in ("e", "times", "super"):
        exponent = 0
    digits = str(mantissa).rjust(places + 1, "0")
    whole, fraction = digits[: len(digits) - places], digits[len(digits) - places :]
    separators = {"comma": ",", "space": " ", "thin": "\u2009", "latex": "{,}"}
    body = _grouped(whole, separators[style]) if style in separators else whole
    if places:
        body += ("," if style == "decimal_comma" else ".") + fraction
    suffix = {
        "e": f"e{exponent}",
        "times": f" x 10^{exponent}",
        "super": f" × 10{str(exponent).translate(_SUPERSCRIPT)}",
    }.get(style, "")
    sign = "-" if negative else ""

    number = _only(f"v = {sign}{body}{suffix} m")

    quantum = Decimal(1).scaleb(exponent - places)
    value = Decimal(mantissa).scaleb(exponent - places)
    assert (-value if negative else value, quantum) in number.readings


_NOISY = st.text(alphabet="0123456789 .,-+^*/$\\{}()_=≈%eExvm²₂⁻\n;", max_size=200)


@given(text=st.one_of(st.text(max_size=200), _NOISY), symbol=st.one_of(st.none(), st.text()))
@settings(max_examples=300, deadline=None)
@example(text="1e999999999999", symbol=None)
@example(text="1" + "0" * 5000, symbol=None)
@example(text="5/0", symbol="(")
@example(text="1 x 10^999", symbol="")
def test_reader_never_raises(text: str, symbol: str | None) -> None:
    """A chat message can hold anything; reading it must not fail the turn."""
    chosen, numbers = select_answer(text, symbol)
    assert (chosen is None) == (not numbers)
    assert all(number.readings for number in numbers)


@pytest.mark.parametrize(
    "text",
    [
        "1 " * 100_000,
        "1,000" * 20_000,
        "1 000" * 20_000,
        "$a " * 4_000,
        "\\frac{" * 3_000,
        "{" * 4_000 + "}" * 4_000,
        "m/" * 6_000,
        "5 " + "m " * 8_000,
        "v2 " * 4_000,
        " " * 20_000 + "-" * 8_000,
    ],
)
def test_long_input_is_bounded(text: str) -> None:
    """A huge or hostile message is cut at 8000 characters and read quickly."""
    started = time.perf_counter()
    select_answer(text, "v2")
    assert time.perf_counter() - started < 3


def test_text_past_the_cap_is_not_read() -> None:
    """The cap is 8000 characters."""
    assert find_numbers(" " * 7999 + "7") != ()
    assert find_numbers(" " * 8000 + "7") == ()


def test_an_equation_in_parentheses_is_an_aside_to_the_answer() -> None:
    """Contracts 6.2: "v2 = 4 m/s (twice v1 = 2 m/s)" answers 4, not the aside's 2."""
    number, _ = select_answer("v2 = 4 m/s (twice v1 = 2 m/s)", "v2")
    assert number is not None and number.readings[0][0] == 4


@pytest.mark.parametrize("written", ["v2 =", "v_2 ="])
def test_a_symbol_is_read_with_or_without_the_underscore(written: str) -> None:
    for symbol in ("v2", "v_2"):
        assert re.fullmatch(rf"{spelled(symbol)} =", written)
