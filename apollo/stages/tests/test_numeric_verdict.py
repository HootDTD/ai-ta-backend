"""Rules 9 and 10 at the one place a student's number is judged."""

from __future__ import annotations

import ast
import dataclasses
import subprocess
import sys
from collections.abc import Mapping
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal, localcontext
from typing import Literal

import pytest
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from apollo.stages.exprread import read_constant
from apollo.stages.numeric_verdict import NumericVerdict, judge_numeric, judge_symbolic
from apollo.stages.numparse import find_numbers
from apollo.stages.script_schema import Diagnostic, StoredNumericCheck, StoredSymbolicCheck
from apollo.stages.tests.source_scan import REPO, scanned_files

_PI = Decimal("3.14159265358979323846264338327950288419716939937510")


def _check(
    expected: Decimal | str,
    unit: str | None = None,
    *,
    symbol: str = "x",
    tol: str = "0",
    expression: str = "1",
    value_kind: Literal["real", "integer"] = "real",
    diagnostics: list[Diagnostic] | None = None,
) -> StoredNumericCheck:
    return StoredNumericCheck(
        type="numeric",
        symbol=symbol,
        latex=symbol,
        expression=expression,
        unit=unit,
        value_kind=value_kind,
        bound=[],
        claimed_value=str(expected),
        expected_value=str(expected),
        expected_exact=str(expected),
        tol_abs=tol,
        worked_line="x",
        diagnostics=diagnostics or [],
        leak_check="strict",
    )


with localcontext(prec=50):
    _S4 = (
        4 + 2 * Decimal(2).sqrt() + 4 * Decimal(3).sqrt() + Decimal(4).sqrt()
    ) / 3  # Simpson, n = 4, sqrt on [0, 4]
    _P2 = _check("162555", "Pa", symbol="P2")
    _V2 = _check(Decimal("392.4").sqrt(), "m/s", symbol="v2")
    _T = _check(Decimal("58.55") / 84, symbol="T", tol="0.00025")
    _S = _check(_S4, symbol="Sn", tol="0.01")
    _CHANGE = _check("10739", "billion dollars", symbol="change")
    _GROWTH = _check(Decimal("10739") / Decimal("2859.5") * 100, "%", symbol="growth", tol="1.749")
    _N = _check("13", symbol="n", value_kind="integer")
    _PI_16 = _check(_PI / 16, symbol="I")
    _INV_LN2 = _check(1 / Decimal(2).ln(), symbol="I")

_Column = Literal["accepted", "too_coarse", "miss"]

# script_sympy.data.md section 4, then the rows only rounding_table.out has.
_TABLE: list[tuple[StoredNumericCheck, _Column, list[str]]] = [
    (
        _P2,
        "accepted",
        [
            "162555 Pa",
            "162,555 Pa",
            "162 555 Pa",
            "1.62555e5 Pa",
            "1.63 x 10^5 Pa",
            "163000 Pa",
            "162500 Pa",
            "162.555 kPa",
            "163 kPa",
            "0.163 MPa",
            "1.63 bar",
            "162555 N/m^2",
            "162555",
            "P2 = 162555 Pa",
            "at section 2 162 555 Pa",
            "1.626 × 10⁵ Pa",
            "162600 Pa",
            "162.6 kPa",
            "P2 = 150000 + 500*(2.25 - 36) + 29430 = 162555 Pa",
        ],
    ),
    (_P2, "too_coarse", ["160000 Pa", "2e5 Pa"]),
    (
        _P2,
        "miss",
        [
            "162555 kPa",
            "162555 m/s",
            "164180 Pa",
            "162180 Pa",
            "162525 Pa",
            "163125 Pa",
            "103695 Pa",
        ],
    ),
    (
        _V2,
        "accepted",
        [
            "19.81",
            "19.8",
            "19.80",
            "1.98e1",
            "19.81 meters per second",
            "19.81 m s^-1",
            "71.3 km/h",
            "sqrt(392.4)",
            "19.809 m/s",
            "19.8090888 m/s",
            "v2 = 19.8",
        ],
    ),
    (_V2, "too_coarse", ["about 20 m/s", "2.0e1 m/s"]),
    (_V2, "miss", ["20.0", "19.6", "19.9", "392.4", "19.81 m", "19.81 m/s^2"]),
    (
        _T,
        "accepted",
        [
            "0.69702",
            "0.69703",
            "0.6970",
            "0.697",
            "0.6971",
            "0.697025",
            "0.6970238",
            "T = 0.125(5.5762) = 0.69703",
        ],
    ),
    (_T, "too_coarse", ["0.70", "0.7"]),
    (_T, "miss", ["0.6931", "0.7083", "1.39405", "0.704", "0.6975", "0.6965", "0.6980"]),
    (_S, "accepted", ["5.2522", "5.25", "5.252", "5.2467", "5.247"]),
    (_S, "too_coarse", ["5.3", "5.2"]),
    (_S, "miss", ["5.3333", "5.30", "5.2000"]),
    (
        _CHANGE,
        "accepted",
        [
            "10739",
            "10,739",
            "$10,739 billion",
            "10.739 trillion dollars",
            "$10.7 trillion",
            "10,700",
            "10,740",
            "10 739",
            "10739 billion dollars",
        ],
    ),
    (_CHANGE, "too_coarse", ["11,000"]),
    (_CHANGE, "miss", ["10,739 million", "-10739"]),
    (
        _GROWTH,
        "accepted",
        [
            "375.56%",
            "375,56 %",
            "376%",
            "375.5%",
            "3.76 x 10^2 %",
            "374.2%",
            "377%",
            "375.56 %",
            "375.56",
            "375.56 percent",
            "375.6",
            "3.76 × 10^2 %",
            "growth = 10739/2859.5*100 = 375.56%",
        ],
    ),
    (_GROWTH, "too_coarse", ["380%"]),
    (
        _GROWTH,
        "miss",
        ["3.7556", "3.76", "379.3%", "384.7%", "78.97%", "475.56%", "26.63%"],
    ),
    (_N, "accepted", ["13", "n = 13", "13.0", "n > 12.91 so n = 13"]),
    (_N, "miss", ["12.91", "12.9", "12", "14"]),
    (
        _PI_16,
        "accepted",
        [
            "pi/16",
            "(1/8)(pi/2) = pi/16",
            "0.196",
            "0.19635",
            "π/16",
            "I = (1/8)(pi/2) = pi/16",
            "0.1963495408",
        ],
    ),
    (_PI_16, "too_coarse", ["0.2"]),
    (_PI_16, "miss", ["pi/8", "pi/32", "π/32"]),
    (_INV_LN2, "accepted", ["1/ln 2", "1/log(2)", "1.4427", "1.44", "1/ln(2)", "1.443"]),
    (_INV_LN2, "miss", ["ln 2", "0.6931"]),
]


@pytest.mark.parametrize(
    ("check", "column", "text"),
    [
        pytest.param(check, column, text, id=f"{check.symbol}-{column}-{text}")
        for check, column, texts in _TABLE
        for text in texts
    ],
)
def test_rounding_only_difference_is_accepted(
    check: StoredNumericCheck, column: _Column, text: str
) -> None:
    """Rule 10: the measured table."""
    verdict = judge_numeric(text, check)
    if column == "accepted":
        assert verdict.is_accepted, verdict
    elif column == "too_coarse":
        assert verdict.outcome == "too_coarse", verdict
    else:
        assert verdict.is_miss, verdict


_UNIT_STYLES: dict[str | None, list[tuple[str, int]]] = {
    # (suffix, power of ten from the expected unit to the written one)
    None: [("", 0), (" units", 0)],
    "Pa": [(" Pa", 0), (" pascals", 0), (" kPa", -3), ("", 0)],
    "m/s": [(" m/s", 0), (" meters per second", 0), (" m s^-1", 0), ("", 0)],
    "%": [("%", 0), (" percent", 0), ("", 0)],
    "billion dollars": [(" billion dollars", 0), (" trillion dollars", -3), ("", 0)],
}
_WRITINGS = [
    "{n}{u}",
    "x = {n}{u}",
    "I think the answer is {n}{u}.",
    "so we get ${n}${u}",
    "≈ {n}{u}",
]


@st.composite
def _rounded_answers(draw: st.DrawFn) -> tuple[StoredNumericCheck, str]:
    unit = draw(st.sampled_from(list(_UNIT_STYLES)))
    digits = draw(st.integers(10**7, 10**8 - 1))
    sign = draw(st.sampled_from([1, -1]))
    expected = Decimal(sign * digits).scaleb(draw(st.integers(-10, -2)))
    suffix, shift = draw(st.sampled_from(_UNIT_STYLES[unit]))
    mode = draw(st.sampled_from([ROUND_HALF_UP, ROUND_DOWN]))
    with localcontext(prec=draw(st.integers(3, 8)), rounding=mode):
        written = (+expected).scaleb(shift)
    style = draw(st.sampled_from(["plain", "commas", "spaces", "e", "times"]))
    mantissa = written.scaleb(-written.adjusted())
    text = {
        "plain": f"{written:f}",
        "commas": f"{written:,f}",
        "spaces": f"{written:,f}".replace(",", " "),
        "e": f"{mantissa:f}e{written.adjusted()}",
        "times": f"{mantissa:f} x 10^{written.adjusted()}",
    }[style]
    return _check(expected, unit), draw(st.sampled_from(_WRITINGS)).format(n=text, u=suffix)


@settings(max_examples=500, deadline=None)
@given(_rounded_answers())
def test_rounded_answer_in_any_supported_format_is_accepted(
    case: tuple[StoredNumericCheck, str],
) -> None:
    """Rule 10: three or more figures, rounded or truncated, however written."""
    check, text = case
    verdict = judge_numeric(text, check)
    assert verdict.is_accepted, (text, check.expected_value, verdict)


_FRAGMENTS = st.sampled_from(
    ["i don't know", "the answer", "is", "=", "pi", "ln", "sqrt(", ")", "/", " ", "Pa", "kPa"]
    + ["%", "162555", "7", "0.5", "-", "e", "^", "billion", "x", ".", ","]
)


@settings(max_examples=500, deadline=None)
@given(st.one_of(st.text(max_size=60), st.lists(_FRAGMENTS, max_size=12).map("".join)))
def test_a_miss_needs_a_number_that_fails_the_stored_value(text: str) -> None:
    """Rule 9: no number, no miss; and a number that is the value is never wrong."""
    verdict = judge_numeric(text, _P2)
    # A closed form such as "pi" or a lone "e" is a number with no digit in it.
    if not any(character.isdigit() for character in text) and read_constant(text) is None:
        assert not verdict.is_miss
    if verdict.is_miss:
        assert verdict.written and verdict.value is not None
    if verdict.outcome == "wrong":
        assert verdict.value != Decimal(_P2.expected_value)
    assert judge_numeric(f"{text}\nP2 = 162555 Pa", _P2).outcome != "wrong"


def test_numeric_miss_only_created_by_code() -> None:
    """Rule 9: nothing else in the stages can make a numeric verdict."""
    constructors = {
        path.relative_to(REPO).as_posix()
        for path in scanned_files("apollo/stages/**/*.py")
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None)) == "NumericVerdict"
    }
    assert constructors == {"apollo/stages/numeric_verdict.py"}


def test_a_wrong_answer_is_judged_without_the_inputs() -> None:
    """``inputs`` is optional: leaving it out only means no carried slip is looked for."""
    check = _check("162555", "Pa", symbol="P2", expression="P1 + rho")
    assert judge_numeric("103695 Pa", check).outcome == "wrong"


@pytest.mark.parametrize(("expected", "texts"), [("0.5", "1 0"), ("0.8", "1 0"), ("0.9", "1")])
def test_short_expected_values_need_their_digits(expected: str, texts: str) -> None:
    """Rule 10: "1" is 0.5 rounded to units, and is still not an answer to credit."""
    for text in texts.split():
        assert judge_numeric(text, _check(expected)).outcome == "too_coarse"
    assert judge_numeric(expected, _check(expected)).outcome == "correct"


@pytest.mark.parametrize(
    ("check", "text", "outcome", "rounded"),
    [
        (_P2, "162555 Pa", "correct", False),
        (_P2, "163 kPa", "correct_rounded", True),
        (_P2, "162555", "unit_missing", False),
        (_P2, "163000", "unit_missing", True),
        (_P2, "162555 kPa", "wrong_unit", False),
        (_P2, "162.555 m", "unit_unknown", False),
        (_P2, "162555 psi", "unit_unknown", False),
        (_V2, "65.0 ft/s", "unit_unknown", False),
        (_V2, "sqrt(392.4) m/s", "correct", False),
        (_V2, "sqrt(392.4) kg", "wrong_unit", False),
        (_V2, "I got sqrt(392.4) kg", "wrong_unit", False),
        (_V2, "sqrt(392.4) ft/s", "unit_unknown", False),
        (_CHANGE, "10,739 million", "wrong_unit", False),
        (_CHANGE, "10739 billion", "unit_missing", False),
        (_CHANGE, "10.739 trillion", "unit_missing", False),
        (_CHANGE, "$10,739", "wrong_unit", False),
        (_check("15"), "15 units", "correct", False),
        (_check("13"), "13 subintervals", "correct", False),
        (_check("0.697"), "69.7%", "correct", False),
        (_check("0.697"), "69.7", "wrong", False),
        (_check("5", "m"), "5 m", "correct", False),
        (_check("5000", "m"), "5 thousand", "unit_missing", False),
        (_check("30", "m"), "30 degrees", "wrong_unit", False),
    ],
)
def test_unit_outcomes(check: StoredNumericCheck, text: str, outcome: str, rounded: bool) -> None:
    """Rule 10 and 6.2: a unit is judged by code, and an unknown one is never a miss."""
    verdict = judge_numeric(text, check)
    assert (verdict.outcome, verdict.rounded) == (outcome, rounded), verdict
    assert verdict.cause == ("units" if outcome == "wrong_unit" else None)


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        ("I got pi/16", "correct"),
        ("the answer is pi/16", "correct"),
        ("it should be 25 pi/400 overall", "correct"),
        ("I got pi/8", "wrong"),
        ("I used pi and got 0.196", "correct_rounded"),
        ("using pi 0.196", "correct_rounded"),
        # A closed form the reader cannot read is not judged on one of its digits.
        ("I got pi/(16 roughly", "no_number"),
    ],
)
def test_a_closed_form_inside_prose_is_not_judged_by_its_digits(text: str, outcome: str) -> None:
    """Rule 9: 16 is not the student's answer when they wrote pi/16."""
    assert judge_numeric(text, _PI_16).outcome == outcome


@pytest.mark.parametrize("text", ["3.7556", "3.76", "the ratio is 3.7556"])
def test_bare_fraction_for_percentage_is_a_units_miss(text: str) -> None:
    """Owner decision: 3.7556 where 375.56% is asked."""
    verdict = judge_numeric(text, _GROWTH)
    assert (verdict.outcome, verdict.cause, verdict.is_miss) == ("wrong_unit", "units", True)


@pytest.mark.parametrize(
    ("check", "inputs", "reported", "text", "carried"),
    [
        pytest.param(
            _check("0.75", expression="change / g1"),
            {"change": Decimal(30), "g1": Decimal(40)},
            {"change": Decimal(36), "other": Decimal(1)},
            "0.9",
            ("change",),
            id="from-an-earlier-step",
        ),
        pytest.param(
            _check("8", symbol="T", expression="(h/2) * f"),
            {"h": Decimal("0.5"), "f": Decimal(32)},
            {"f": Decimal(36)},
            "T = 9",
            ("f",),
            id="from-an-earlier-check-of-the-same-step",
        ),
    ],
)
def test_carried_slip_is_not_charged_twice(
    check: StoredNumericCheck,
    inputs: Mapping[str, Decimal],
    reported: Mapping[str, Decimal],
    text: str,
    carried: tuple[str, ...],
) -> None:
    """6.2 "also accepted": their own earlier value, put through the right expression."""
    assert judge_numeric(text, check, inputs=inputs).is_miss
    verdict = judge_numeric(text, check, inputs=inputs, reported=reported)
    assert verdict.is_accepted and verdict.carried == carried, verdict


def test_carried_slip_does_not_excuse_another_value() -> None:
    """The re-evaluation is exact: no tolerance, and nothing for a calculus check."""
    check = _check("0.75", expression="change / g1")
    inputs = {"change": Decimal(30), "g1": Decimal(40)}
    wrong = judge_numeric("0.9", check, inputs=inputs, reported={"change": Decimal(32)})
    assert (wrong.outcome, wrong.carried) == ("wrong", ())
    zero = judge_numeric(
        "0.9",
        _check("0.75", expression="g1 / change"),
        inputs=inputs,
        reported={"change": Decimal(0)},
    )
    assert zero.outcome == "wrong"
    calculus = _check("0.5", expression="integrate(t, (t, 0, a))")
    calculus = calculus.model_copy(update={"bound": ["t"]})
    verdict = judge_numeric("2", calculus, inputs={"a": Decimal(1)}, reported={"a": Decimal(2)})
    assert verdict.outcome == "wrong"


def test_early_result_is_not_a_miss() -> None:
    """6.2 early: a later step's value is stored, not charged."""
    later = [_check("999", "Pa", symbol="F"), _check("162555", "Pa", symbol="P2")]
    verdict = judge_numeric("P2 = 162555 Pa", _V2, later=later)
    assert (verdict.outcome, verdict.matched_symbol, verdict.is_miss) == ("early", "P2", False)
    assert judge_numeric("162555 m", _V2, later=later).outcome == "wrong"


@pytest.mark.parametrize("text", ["19.81 m/s, or maybe 25 m/s", "it is 19.8 and h = 20 m"])
def test_ambiguous_message_is_not_a_miss(text: str) -> None:
    """6.2 ambiguous: another number in the message is the answer."""
    verdict = judge_numeric(text, _V2)
    assert (verdict.outcome, verdict.is_miss) == ("ambiguous", False)


def _diagnosed(*entries: tuple[str, str, str]) -> StoredNumericCheck:
    diagnostics = [
        Diagnostic.model_validate({"category": category, "part": part, "value": value})
        for category, part, value in entries
    ]
    return _check("162555", "Pa", diagnostics=diagnostics)


@pytest.mark.parametrize(
    ("entries", "text", "cause", "part", "symbol"),
    [
        ([("wrong_formula", "v1", "162180")], "162180 Pa", "wrong_formula", "v1", None),
        ([("wrong_formula", "v1", "162180.4")], "162.18 kPa", "wrong_formula", "v1", None),
        # Three figures are a coincidence too often.
        ([("sign", "g", "103695")], "104000 Pa", None, None, None),
        ([("other_step", "v2", "6")], "6", "other_step", "v2", "v2"),
        ([("sign", "g", "103695"), ("wrong_input", "g", "103695")], "103695", "unknown", "g", None),
        ([("sign", "g", "103695"), ("units", "P", "103695")], "103695", "unknown", None, None),
        ([("sign", "g", "103695"), ("sign", "v1", "103695")], "103695", "sign", None, None),
        ([("sign", "g", "103695")], "158000 Pa", None, None, None),
    ],
)
def test_diagnosis_guards(
    entries: list[tuple[str, str, str]],
    text: str,
    cause: str | None,
    part: str | None,
    symbol: str | None,
) -> None:
    """6.2 wrong: a cause only for a precise match, and only what every match shares."""
    verdict = judge_numeric(text, _diagnosed(*entries))
    assert verdict.outcome == "wrong"
    assert (verdict.cause, verdict.part, verdict.matched_symbol) == (cause, part, symbol)


@settings(max_examples=300, deadline=None)
@given(st.decimals(min_value=-(10**6), max_value=10**6, places=3))
def test_verdict_never_contains_the_expected_value(written: Decimal) -> None:
    """Rule 5: module B may pass a verdict on to a prompt."""
    check = _check(
        "162555.4321",
        "Pa",
        diagnostics=[Diagnostic(category="sign", part="g", value="103695.4321")],
    )
    verdict = judge_numeric(f"{written:f} Pa", check)
    assume(not verdict.is_accepted)
    values = dataclasses.asdict(verdict).values()
    for secret in ("162555.4321", "103695.4321"):
        assert all(secret not in str(value) for value in values), verdict


def test_no_number() -> None:
    assert judge_numeric("I really don't know", _P2) == NumericVerdict("no_number")


def _symbolic() -> StoredSymbolicCheck:
    return StoredSymbolicCheck.model_validate(
        {
            "type": "symbolic",
            "symbol": "F",
            "latex": "F(x)",
            "variable": "x",
            "expression": "x**2",
            "verify": {"kind": "derivative_equals", "of": "2*x"},
            "up_to_constant": True,
            "domain": [1.0, 7.0],
            "samples": [{"x": str(x), "value": str(x * x)} for x in range(1, 8)],
            "worked_line": "x",
        }
    )


@pytest.mark.parametrize(
    ("text", "outcome"),
    [
        ("F(x) = x^2 + C", "correct"),
        ("x*x + 3", "correct"),
        ("2x^2", "wrong"),
        ("I think it is a parabola", "unreadable"),
        ("ln(x - 100)", "unreadable"),
    ],
)
def test_symbolic_verdicts(text: str, outcome: str) -> None:
    """6.1: a function is compared at the stored samples, and never guessed."""
    assert judge_symbolic(text, _symbolic()) == outcome


def test_turn_path_modules_do_not_load_sympy() -> None:
    """S12: SymPy stays at authoring time."""
    code = "import sys, apollo.stages.numeric_verdict; sys.exit('sympy' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], cwd=REPO, check=False).returncode == 0


@pytest.mark.parametrize(
    "message",
    [
        "(4 m/s)",
        "the speed (v2) is (4 m/s)",
        "(h = 4 m/s)",
        "v2 = 4 m/s (twice v1 = 2 m/s)",
        "(14.4 km/h)",
    ],
)
def test_a_compound_unit_inside_parentheses_is_read(message: str) -> None:
    """Rule 10: a right answer with the right unit is accepted, brackets or not."""
    assert judge_numeric(message, _check("4", "m/s", symbol="v2")).outcome == "correct"


@pytest.mark.parametrize("message", ["1/2pi", "1/2 pi", "I = 1/2pi"])
def test_an_unbracketed_factor_after_a_division_is_never_a_miss(message: str) -> None:
    """Rule 9: 1/2pi may mean 1/(2 pi), so code does not judge it."""
    with localcontext(prec=50):
        check = _check(1 / (2 * _PI), symbol="I", tol="0.0005")
    assert not judge_numeric(message, check).is_miss
    assert judge_numeric("1/(2pi)", check).outcome == "correct"


@pytest.mark.parametrize("message", ["1/x(x+1)", "f(x) = 1/x(x+1)"])
def test_an_ambiguous_quotient_is_unreadable_not_wrong(message: str) -> None:
    """Rule 9: a function with two plausible meanings goes to the judge."""
    check = StoredSymbolicCheck.model_validate(
        {
            "type": "symbolic",
            "symbol": "f",
            "variable": "x",
            "latex": "f",
            "expression": "1/(x*(x+1))",
            "verify": {"kind": "equals", "of": "1/(x*(x+1))"},
            "domain": [1, 2],
            "up_to_constant": False,
            "samples": [
                {"x": str(x), "value": str(1 / (x * (x + 1)))}
                for x in (Decimal(f"1.{i}") for i in range(1, 8))
            ],
            "worked_line": "f",
        }
    )
    assert judge_symbolic(message, check) == "unreadable"
    assert judge_symbolic("1/(x(x+1))", check) == "correct"


@pytest.mark.parametrize("message", ["4 ms^-1", "4 ms\u207b\u00b9", "4 ms-1"])
def test_ms_to_the_minus_one_is_asked_again_not_missed(message: str) -> None:
    """Rule 9: courses write ms^-1 for m/s, SI reads it as per millisecond."""
    verdict = judge_numeric(message, _check("4", "m/s", symbol="v2"))
    assert verdict.outcome == "unit_unknown"


def _plain(symbol: str, expected: str, unit: str | None) -> StoredNumericCheck:
    return _check(expected, unit, symbol=symbol)


_SPEED = _plain("v2", "4", "m/s")
_DENSITY = _plain("rho", "1000", "kg/m^3")
_PRESSURE = _plain("P2", "194000", "Pa")
_WORK = _plain("W", "500", "J")
_GRAVITY = _plain("g", "9.81", "m/s^2")
_PRICE = _plain("C", "250", "dollars")
_RATIO = _plain("T", "0.697", None)


@pytest.mark.parametrize(
    ("check", "text", "readable"),
    [
        (_SPEED, "4 m.s^-1", True),
        (_SPEED, "4 m.s-1", True),
        (_SPEED, "4 m·s⁻¹", True),
        (_SPEED, "4 meters a second", False),
        (_SPEED, "4 meters-per-second", True),
        (_SPEED, "4 meters each second", False),
        (_SPEED, "4 m.p.s", False),
        (_SPEED, "4 m (per second)", False),
        (_SPEED, "4 m s -1", False),
        (_SPEED, "4 metres persecond", False),
        (_SPEED, "4 m s to the minus one", False),
        (_SPEED, "4 m over s", False),
        (_SPEED, "4 m . s^-1", False),
        (_SPEED, "4 m s- 1", False),
        (_SPEED, "4 m•s^-1", True),
        (_DENSITY, "1000 kg per cubic metre", True),
        (_DENSITY, "1000 kg.m^-3", True),
        (_DENSITY, "1000 kg per cu. m", False),
        (_DENSITY, "1000 kg per metre cubed", True),
        (_PRESSURE, "194000 newtons per square metre", True),
        (_PRESSURE, "194000 N.m^-2", True),
        (_GRAVITY, "9.81 m.s^-2", True),
        (_WORK, "500 N.m", True),
        (_WORK, "500 newton-meters", True),
        (_RATIO, "0,697", True),
        (_RATIO, "T = 0,697", True),
        (_RATIO, "0,6970", True),
        (_PRESSURE, "194 kPa (to 3 sig figs)", False),
        (_PRESSURE, "P2 = 194000 Pa (v1 = 2 m/s)", True),
        (_SPEED, "P2 = 194000 Pa (v2 is 4 m/s, v1 = 2 m/s)", False),
        (_RATIO, "1.000,697", False),
        (_plain("x", "1.5", None), "1,500", False),
        (_plain("x", "1.5", "m"), "x = 1,500 m", False),
    ],
)
def test_a_correct_answer_in_an_awkward_spelling_is_never_a_miss(
    check: StoredNumericCheck, text: str, readable: bool
) -> None:
    """Rule 9: a miss only on a fully read answer; readable spellings are accepted."""
    verdict = judge_numeric(text, check)
    assert not verdict.is_miss, verdict
    if readable:
        assert verdict.outcome == "correct", verdict


@pytest.mark.parametrize(
    ("check", "text"),
    [
        (_PRESSURE, "200 kPa (to 3 sig figs)"),
        (_SPEED, "I used 2 and 9 and got 7"),
        (_SPEED, "v1 = 2 and then it is 7"),
        (_SPEED, "v2 = 2*9 m/s"),
        (_SPEED, "5 m.p.s"),
        (_PRESSURE, "P2 = 5 psi.m-2"),
        (_RATIO, "5 ft.s^-1"),
        (_PRESSURE, "0.194 gigapascals"),
        (_PRESSURE, "1.94 tonnes"),
    ],
)
def test_a_guess_or_a_half_read_answer_is_not_a_miss(check: StoredNumericCheck, text: str) -> None:
    """Rule 9: unsure which number, or what unit, means asking again."""
    verdict = judge_numeric(text, check)
    assert verdict.outcome in ("ambiguous", "unit_unknown"), verdict


@pytest.mark.parametrize(
    ("text", "unit_text"),
    [("4 m.p.s", "m.p.s"), ("4 m s -1", "m s -1"), ("4 meters a second", "meters a second")],
)
def test_an_unread_unit_run_is_consumed_whole(text: str, unit_text: str) -> None:
    """No digit of a unit nobody could read is taken for a second number."""
    (number,) = find_numbers(text)
    assert (number.unit_unknown, number.unit_text) == (True, unit_text)


@pytest.mark.parametrize(
    ("check", "text"),
    [
        (_SPEED, "5 m/s"),
        (_SPEED, "4 kg"),
        (_SPEED, "v2 = 5 m/s."),
        (_SPEED, "I think it's 4 kg"),
        (_SPEED, "v2 = 3*2 = 6 m/s"),
        (_SPEED, "3 * 2 = 6"),
        (_DENSITY, "1000 kg"),
        (_PRESSURE, "P2 = 200,500 Pa"),
        (_WORK, "500 N"),
        (_GRAVITY, "9.81 m/s"),
        (_PRICE, "$310"),
        (_RATIO, "0,9"),
        (_RATIO, "1,500"),
        (_SPEED, "3 m/s a lot"),
    ],
)
def test_a_plainly_written_mistake_is_still_a_miss(check: StoredNumericCheck, text: str) -> None:
    """Rule 9: asking again must not swallow real mistakes."""
    assert judge_numeric(text, check).is_miss


_SPELLINGS: list[tuple[StoredNumericCheck, str, list[str]]] = [
    (
        _SPEED,
        "4",
        [
            " m/s",
            " m.s^-1",
            " m.s-1",
            " m·s⁻¹",
            " m s^-1",
            " m*s^-1",
            " meters per second",
            " meters-per-second",
            " meters a second",
            " metres each second",
            " m.sec^-1",
            " m per sec",
            " m persecond",
            " m.p.s",
            " mps",
            " m s -1",
            " ms^-1",
            " m/sec",
            r" \text{m}\cdot\text{s}^{-1}",
            " m over s",
            " m . s^-1",
            " m s- 1",
            " m÷s",
            " m_s^-1",
            "",
        ],
    ),
    (
        _DENSITY,
        "1000",
        [
            " kg/m^3",
            " kg/m³",
            " kg.m^-3",
            " kg m-3",
            " kg per cubic metre",
            " kg/cubic metre",
            " kilograms per metre cubed",
            " kg per cu m",
            " kg a cubic meter",
            " kg/m.m.m",
        ],
    ),
    (
        _PRESSURE,
        "194000",
        [
            " Pa",
            " N/m^2",
            " N.m^-2",
            " newtons per square metre",
            " N per sq m",
            " newton/square-metre",
            " pascals",
            " N m-2",
        ],
    ),
    (_WORK, "500", [" J", " N.m", " N·m", " newton-meters", " newton meters", " N-m", " joules"]),
    (
        _GRAVITY,
        "9.81",
        [
            " m/s^2",
            " m.s^-2",
            " m s-2",
            " m/s/s",
            " meters per second squared",
            " metres per square second",
            " m per second per second",
            " m/sec2",
        ],
    ),
    (_PRICE, "250", [" dollars", " USD", "", " dollars total", " dollars per unit"]),
    (_RATIO, "0.697", ["", " units", " ratio", " - no units"]),
]
_DECORATIONS = [
    ("", ""),
    ("", "."),
    ("{s} = ", ""),
    ("I think it is ", " I guess"),
    ("≈ ", ", roughly"),
    ("", " (to 3 sig figs)"),
    ("", " (v1 = 2 m/s)"),
    ("after 2 tries: ", "!"),
]  # fmt: skip
_DECORATED = [
    (check, f"{before.format(s=check.symbol)}{value}{unit}{after}")
    for check, value, units in _SPELLINGS
    for unit in units
    for before, after in _DECORATIONS
]


def test_no_decorated_correct_answer_is_a_miss() -> None:
    """Rule 9 itself: whatever surrounds a right answer, it never costs a try."""
    assert len(_DECORATED) >= 200
    missed = [(text, v) for check, text in _DECORATED if (v := judge_numeric(text, check)).is_miss]
    assert not missed, (len(missed), missed[:10])


@pytest.mark.parametrize(
    ("check", "text"),
    [(_SPEED, "4 m/s a lot"), (_SPEED, "4 m/s per the table"), (_SPEED, "4 m/s-ish")],
)
def test_prose_after_a_unit_does_not_make_it_unread(check: StoredNumericCheck, text: str) -> None:
    """Rule 10: only unit-like text after a unit is more unit."""
    assert judge_numeric(text, check).outcome == "correct"


_STRESS = _plain("P2", "2500000", "Pa")
_TUG = _plain("F", "1500", "N")
_TIMER = _plain("t", "90", "s")
_CASH = _plain("change", "10739", "billion dollars")

# Unit or scale written before the number, bracketed, after a comma, in a
# spelling the table lacks, or after a currency sign.
_UNREAD_SCALES: list[tuple[StoredNumericCheck, str]] = [
    (check, text)
    for check, texts in [
        (
            _PRESSURE,
            "194 in kPa; 194 (kPa); 194 [kPa]; 194, kPa; 194, in kPa; P2 = 194 (in kPa);"
            "in kPa: 194; kPa: 194; P2 (kPa) = 194; P2 [kPa] = 194; 194 kPascals;"
            "194 kilo pascals; 194 kilo Pa; 194 Kilo-pascals; 194 kpascal; 194 kPaa; 194 kPag",
        ),
        (_SPEED, "in km/h: 14.4; 14.4 (km/h); 14.4, in km/h; 400 (cm/s)"),
        (_DENSITY, "1 (g/cm^3)"),
        (_WORK, "0.5 (kJ); 0.5 kilo joules"),
        (_TIMER, "1.5 (min)"),
        (_STRESS, "2.5 (MPa); 2.5 (million); 2.5 mega pascals"),
        (_TUG, "1.5 kilo newtons; 1.5 kilo-Newtons; 1.5 K N"),
        (
            _CASH,
            "$10,739 billions; $10,739 (billions); $10,739 [billion]; $10,739, in billions;"
            "$10739 (in billions); $10,739 - billions; $ 10,739 (billions);"
            "10,739 dollars (in billions)",
        ),
    ]
    for text in (part.strip() for part in texts.split(";"))
] + [(_P2, "162.555")]


@pytest.mark.parametrize(
    ("check", "text"), [pytest.param(c, t, id=f"{c.symbol}-{t}") for c, t in _UNREAD_SCALES]
)
def test_an_unread_unit_or_scale_is_never_a_miss(check: StoredNumericCheck, text: str) -> None:
    """Rule 9: a number that is right at some other scale is asked again."""
    verdict = judge_numeric(text, check)
    assert not verdict.is_miss, verdict


@pytest.mark.parametrize(
    ("check", "text"),
    [
        (_PRESSURE, "19400"),
        (_PRESSURE, "206000 Pa"),
        (_SPEED, "5 m/s"),
        (_SPEED, "4 kg"),
        (_CASH, "$9,000 billion"),
        (_plain("g", "25", "%"), "35%"),
    ],
)
def test_a_value_right_at_no_scale_is_still_a_miss(check: StoredNumericCheck, text: str) -> None:
    """Rule 9: the scale gate does not excuse a wrong number."""
    assert judge_numeric(text, check).is_miss


# What one written unit is worth in the check's unit.
_OTHER_SCALES = ("1e-9", "1e-6", "0.001", "0.01", "100", "1000", "1e6", "1e9", "1e12")
_UNREADABLE = ["{n}", "{n} (zz)", "{n} [zz]", "{n}, in zz", "{n} zz", "in zz: {n}", "(zz) {n}"]
_DIMENSIONED = [_SPEED, _DENSITY, _PRESSURE, _WORK, _TIMER, _TUG, _plain("d", "12", "m"), _CASH]


def test_the_value_at_another_scale_is_never_a_miss() -> None:
    """Rule 9: the scale gate, whatever unreadable text surrounds the number."""
    missed = []
    for check in _DIMENSIONED:
        for scale in _OTHER_SCALES:
            written = f"{Decimal(check.expected_value) / Decimal(scale):f}"
            for wrapper in _UNREADABLE:
                text = wrapper.format(n=written)
                if (verdict := judge_numeric(text, check)).is_miss:
                    missed.append((check.symbol, text, verdict.outcome))
    assert not missed, (len(missed), missed[:10])


_KMH = _plain("v", "20", "m/s")
_AREA = _plain("A", "0.005", "m^2")


@pytest.mark.parametrize(
    ("check", "text"),
    [
        (_KMH, "72 (km/h)"),
        (_KMH, "v (km/h) = 72"),
        (_plain("Q", "0.002", "m^3/s"), "7.2 (m^3/h)"),
        (_AREA, "50 (cm^2)"),
        (_AREA, "A (cm^2) = 50"),
        (_PRESSURE, "19.4 (N/cm^2)"),
        # 1e5 is no listed power of ten: only the units table reaches it.
        (_PRESSURE, "1.94 (bar)"),
    ],
)
def test_an_exact_answer_at_another_scale_is_never_a_miss(
    check: StoredNumericCheck, text: str
) -> None:
    """Rule 9: scale gate, including factors no Decimal holds exactly and area prefixes."""
    verdict = judge_numeric(text, check)
    assert not verdict.is_miss, verdict


def test_an_exact_answer_through_an_inexact_factor_is_correct() -> None:
    """Rule 10: km/h to m/s is 5/18; the division's residue is not the student's rounding."""
    verdict = judge_numeric("72 km/h", _KMH)
    assert (verdict.outcome, verdict.rounded) == ("correct", False), verdict
