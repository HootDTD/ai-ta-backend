"""A judge's "same" is enough to accept an answer; what can cost a try is unchanged
(owner decision, 2026-12-24: "1 and a 1/2 should work")."""

from __future__ import annotations

import time
from collections.abc import Sequence

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from apollo.stages.practice.engine import (
    JudgeResult,
    Said,
    StatedValue,
    Transition,
    verify_quotes,
)
from apollo.stages.practice.state import PracticeState, ReportedValue
from apollo.stages.practice.tests import _builders
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.script_schema import StoredNumericCheck, StoredScript


def _rewritten(
    script: StoredScript, step: int, *checks: tuple[str, str, str | None]
) -> StoredScript:
    """``script`` with the first numeric checks of ``step`` given (symbol, value, unit)."""
    target = script.steps[step]
    new = list(target.checks)
    for index, (symbol, value, unit) in enumerate(checks):
        new[index] = new[index].model_copy(
            update={
                "symbol": symbol,
                "latex": symbol,
                "expected_value": value,
                "unit": unit,
                "tol_abs": "0",
                "diagnostics": [],
                "expression": value,  # so no earlier value can be carried into it
            }
        )
        assert isinstance(new[index], StoredNumericCheck)
    steps = list(script.steps)
    steps[step] = target.model_copy(update={"checks": new})
    return script.model_copy(update={"steps": steps})


def _at_value(value: str, unit: str | None = None) -> tuple[StoredScript, PracticeState]:
    """The second step of the packaged fluid problem, asking for ``value``."""
    script = _rewritten(_builders.fluid_numeric(), 1, ("r", value, unit))
    return script, _builders.play(script, "v2 = 4 m/s")[-1].state


def _two_checks(*met: str) -> tuple[StoredScript, PracticeState]:
    """One step asking for m = 2 and r = 1.5, after ``met`` messages."""
    script = _rewritten(_builders.fluid_combined(), 0, ("m", "2", None), ("r", "1.5", None))
    return script, _builders.play(script, *met)[-1].state


def _slipped() -> tuple[StoredScript, PracticeState]:
    """The pressure step after v2 was shown, having last been answered 5 m/s."""
    script = _builders.fluid_numeric()
    return script, _builders.play(script, "v2 = 5 m/s", "v2 = 5 m/s")[-1].state


def _item(number: str, said: Said, quote: str, *, unit: str = "", check: int = 0) -> StatedValue:
    return StatedValue(check=check, number=number, unit=unit, quote=quote, verdict=said)


def _answer(
    script: StoredScript, state: PracticeState, message: str, *stated: StatedValue
) -> Transition:
    judged = verify_quotes(JudgeResult(kind="answer", stated=list(stated)), message)
    return _builders.answer(state, script, Turn(message, judged))


_RATIO = "1.5"
_SQRT2 = "1.4142135623730951"
_QUARTER_PI = "0.7853981633974483"
_E_SQUARED = "7.3890560989306495"
# (expected value, unit, message, the judge's number as a decimal, a fraction, in words)
_CORRECT: tuple[tuple[str, str | None, str, tuple[str, ...]], ...] = (
    (_RATIO, None, "3/2", ("1.5", "3/2")),
    (_RATIO, None, "p1/p2 = 3/2", ("1.5", "3/2", "p1/p2 = 3/2")),
    (_RATIO, None, "1 and a 1/2", ("1.5", "3/2", "1 and a 1/2")),
    (_RATIO, None, "1 1/2", ("1.5", "3/2", "1 1/2")),
    (_RATIO, None, "one and a half", ("1.5", "3/2", "one and a half")),
    (_RATIO, None, "one and a 1/2", ("1.5", "3/2", "one and a 1/2")),
    (_RATIO, None, "three halves", ("1.5", "3/2", "three halves")),
    (_RATIO, None, "1.5", ("1.5", "3/2")),
    (_RATIO, None, "6/4", ("1.5", "3/2", "6/4")),
    (_SQRT2, None, "sqrt(2)", ("1.414", "sqrt(2)", "root 2")),
    (_SQRT2, None, r"\sqrt{2}", ("1.414", r"\sqrt{2}", "the square root of 2")),
    (_QUARTER_PI, None, "pi/4", ("0.785", "pi/4", "a quarter of pi")),
    (_E_SQUARED, None, "e^2", ("7.389", "e^2", "e squared")),
)


@pytest.mark.parametrize(
    ("expected", "unit", "message", "number"),
    [
        (expected, unit, message, number)
        for expected, unit, message, numbers in _CORRECT
        for number in numbers
    ],
)
def test_a_judges_same_accepts_however_the_value_is_written(
    expected: str, unit: str | None, message: str, number: str
) -> None:
    script, state = _at_value(expected, unit)

    result = _answer(script, state, message, _item(number, "same", message))

    assert result.closed_steps == (1,) and not result.miss


@pytest.mark.parametrize(
    ("message", "number", "unit"),
    [
        ("194 kPa", "194", "kPa"),
        ("194 kPa", "194000", "Pa"),
        ("194 kPa", "388/2", "kPa"),
        ("194 kPa", "194 kPa", "kPa"),
        ("one hundred and ninety four kPa", "one hundred and ninety four", "kPa"),
    ],
)
def test_a_value_in_another_scale_of_the_unit_is_accepted(
    message: str, number: str, unit: str
) -> None:
    script, state = _at_value("194000", "Pa")

    result = _answer(script, state, message, _item(number, "same", message, unit=unit))

    assert result.closed_steps == (1,) and not result.miss


@pytest.mark.parametrize(
    ("message", "number"),
    [
        ("one and a half", "0.5"),
        ("1 and a 1/2", "1/2"),
        ("three halves", "3.5"),
        ("sqrt(2)", "sqrt(3)"),
    ],
)
def test_a_same_that_contradicts_the_judges_own_number_is_a_free_re_ask(
    message: str, number: str
) -> None:
    script, state = _at_value(_RATIO)

    result = _answer(script, state, message, _item(number, "same", message))

    assert not result.miss and not result.closed_steps
    assert [cell.cell for cell in result.cells] == ["reask"]


@pytest.mark.parametrize(
    ("number", "unit"), [("206", "m/s"), ("206", "kg"), ("one hundred and ninety four", "m/s")]
)
def test_a_unit_code_can_read_as_wrong_is_not_accepted_on_the_judges_word(
    number: str, unit: str
) -> None:
    script, state = _at_value("194000", "Pa")
    message = f"{number} {unit}"

    result = _answer(script, state, message, _item(number, "same", message, unit=unit))

    assert not result.miss and not result.closed_steps


def test_a_unit_the_student_did_not_write_is_not_believed() -> None:
    script, state = _at_value("194000", "Pa")

    result = _answer(script, state, "194", _item("194", "same", "194", unit="kPa"))

    assert not result.miss and not result.closed_steps


@pytest.mark.parametrize(
    ("message", "number", "accepted"),
    [
        ("it is 1.5", "3/2", True),
        ("the ratio comes to 6/4", "one and a half", True),
        ("it is 2.5", "1.5", False),
        ("one and a half", "1.5", False),
        ("it is 1.5", "0.5", False),
    ],
)
def test_a_quote_that_is_not_in_the_message_needs_code_to_read_a_right_value(
    message: str, number: str, accepted: bool
) -> None:
    script, state = _at_value(_RATIO)

    result = _answer(script, state, message, _item(number, "same", "the value is 1.5"))

    assert bool(result.closed_steps) is accepted and not result.miss


def test_a_value_used_for_another_check_does_not_answer_this_one() -> None:
    script = _rewritten(_builders.fluid_combined(), 0, ("m", "1.5", None), ("r", "1.5", None))
    state = _builders.opened(script).state
    used = ReportedValue(text="1.5", value="1.5", unit=None)
    first = state.steps[0].model_copy(update={"met": [0], "reported": {"m": used}})
    state = state.model_copy(update={"steps": [first, *state.steps[1:]]})

    result = _answer(script, state, "so 1.5", _item("1.5", "same", "so 1.5", check=1))

    assert not result.miss and not result.closed_steps
    assert [cell.cell for cell in result.cells] == ["reask"]


def test_both_checks_of_a_step_close_on_the_judges_same() -> None:
    script, state = _two_checks()
    message = "MRS is 2 because a/b = 2/1 = 2. The price ratio is one and a half."

    result = _answer(
        script,
        state,
        message,
        _item("2", "same", "MRS is 2"),
        _item("one and a half", "same", "one and a half", check=1),
    )

    assert sorted(result.state.steps[0].met) == [0, 1] and not result.miss


def test_a_newly_accepted_check_does_not_change_what_the_next_one_costs() -> None:
    """On staging "4/2" left check 0 open, so check 1's 2.0 was its value given
    again and cost nothing."""
    script, state = _two_checks()
    message = "the ratio is 2.0 and MRS is 4/2"

    result = _answer(
        script,
        state,
        message,
        _item("4/2", "same", "MRS is 4/2"),
        _item("2.0", "different", "ratio is 2.0", check=1),
    )

    assert result.state.steps[0].met == [0] and not result.miss


def test_too_few_digits_in_the_judges_number_still_asks_for_more() -> None:
    script, state = _at_value(_SQRT2)

    result = _answer(script, state, "about one point four", _item("1.4", "same", "one point four"))

    assert [cell.cell for cell in result.cells] == ["digits"] and not result.miss


# (message, the judge's transcription). The expected value is 1.5.
_RATIO_ROWS: tuple[tuple[str, str], ...] = (
    # mixed numbers
    ("the ratio is 1 1/2", "1/2"),
    ("the ratio is 1 and 1/2", "1/2"),
    ("1 and a 1/2", "1/2"),
    ("1 and a 1/2", "0.5"),
    ("1 and a 1/2", "1.5"),
    ("one and 1/2", "1/2"),
    ("one and a 1/2", "1/2"),
    ("one 1/2", "1/2"),
    ("1 & 1/2", "1/2"),
    ("1 whole and 1/2", "1/2"),
    ("2 and 1/2", "1/2"),
    ("1 and 1/3", "1 1/3"),
    ("1 and 1/3", "1/3"),
    ("one and a half", "1.5"),
    # expressions
    ("the ratio is 1 + 1/2", "1/2"),
    ("1 + (1/2)", "1/2"),
    ("1+(1/2)", "1/2"),
    ("1(1/2)", "1/2"),
    ("3 * (1/2)", "1/2"),
    ("3(1/2)", "1/2"),
    ("3 x 1/2", "1/2"),
    ("3 times 1/2", "1/2"),
    ("1/2 + one", "1/2"),
    ("1/2 squared", "1/2"),
    ("half of 1/2", "1/2"),
    ("1 + 3/2", "3/2"),
    ("(3/2)^2", "3/2"),
    ("sqrt(3/2)", "3/2"),
    ("4 3/2", "3/2"),
    ("3/2x", "3/2"),
    ("2*3/2", "3/2"),
    ("the ratio is 3/2 + 1", "3/2"),
    # hedges
    ("either 2 or 1.5, not sure", "2"),
    ("either 3 or 1.5, not sure", "3"),
    ("is it 1.5?", "1.5"),
    ("1/2 or 2/3 or 3/2", "2/3"),
    ("maybe 3/2 or 2/3?", "2/3"),
    ("ratio = 2, 3 or 1.5", "2"),
    ("it is definitely not 1.5", "1.5"),
    ("not 3/2", "3/2"),
    ("I read section 1.5", "1.5"),
    # a right value beside a wrong one
    ("It's 0.67, not 1.5", "0.67"),
    ("It's 2/3, not 3/2", "2/3"),
    ("the inverse is 2/3 so the ratio is 1.5", "2/3"),
    ("the ratio is 1.5, up from 2/3", "2/3"),
    ("the ratio is 2.5, see section 1.5", "2.5"),
    ("the ratio is 2.5 because p1 is 1.5", "2.5"),
    ("ratio 0.5. the other student got 1.5", "0.5"),
    ("price ratio = 2, not 1.5", "2"),
    ("price ratio = 2 and not 3/2", "2"),
    ("ratio = 2 where p1 is 1.5", "2"),
    ("price_ratio = 2 (section 1.5)", "2"),
    ("MRS = 2 and price_ratio = 2, not 1.5", "2"),
    # plainly wrong, or nothing to read
    ("2/3", "2/3"),
    ("0.67", "0.67"),
    ("the ratio is 2/3", "2/3"),
    ("one half", "0.5"),
    ("one half", "one half"),
    ("sqrt(3)", "sqrt(3)"),
    ("pi/4", "0.785"),
    ("the ratio is 1.5 kg", "1.5"),
    ("3/2/2", "3/2"),
    ("3/2/2026", "3/2"),
    ("3/0", "3/0"),
    ("13/2", "1/2"),
)
# The pressure step after the slip: 194000 Pa is right, 189500 Pa follows from v2 = 5.
_SLIPPED_ROWS: tuple[tuple[str, str], ...] = (
    ("I get 300 kPa. At first I had 189.5 kPa", "300"),
    ("300 kPa, not 189.5 kPa", "300"),
    ("P2 is 300000 Pa. My first try was 189500 Pa", "300000"),
    ("either 300000 Pa or 189500 Pa", "300000"),
    ("189.5 kPa", "189.5"),
    ("206 kPa, not 194 kPa", "206"),
    ("388/2 Pa", "388/2"),
    ("388/2 kPa", "388"),
)


def _judge_answers(message: str, number: str, unit: str) -> Sequence[Sequence[StatedValue]]:
    """different (short and whole quote), unclear, nothing, two items."""
    short = number if number in message else message
    return (
        [_item(number, "different", f"{short} {unit}".strip(), unit=unit)],
        [_item(number, "different", message, unit=unit)],
        [_item(number, "unclear", message, unit=unit)],
        [],
        [
            _item(number, "different", message, unit=unit),
            _item("1.5", "same", message, unit=unit),
        ],
    )


def _cells(script: StoredScript, state: PracticeState, message: str, number: str, unit: str) -> str:
    """One letter per judge answer: accept, charge, digits or reask; upper case
    when the turn cost a try."""
    letters = ""
    for stated in _judge_answers(message, number, unit):
        result = _answer(script, state, message, *stated)
        (cell,) = result.cells
        assert result.miss == (cell.cell == "charge")
        letters += cell.cell[0].upper() if result.miss else cell.cell[0]
    return letters


_STAGING_RATIO: tuple[str, ...] = (
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrCr",
    "rrrCr",
    "rrrCr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrrr",
    "rrrCr",
    "rrrCr",
    "rrrCr",
    "rrrar",
    "rrrar",
    "rrrrr",
    "rrrar",
    "aaaaa",
    "rrrar",
    "ddddd",
    "dddar",
    "CCrar",
    "rrrar",
    "rrrar",
    "CCrrr",
    "ddddd",
    "rrrar",
    "rrrar",
    "rrrar",
    "CCrar",
    "rrrar",
    "rrrar",
    "CCrrr",
    "CCrar",
    "CCrar",
    "CCrar",
    "ddddd",
    "ddddd",
    "ddddd",
    "ddddd",
    "ddddd",
    "CCrCr",
    "CCrCr",
    "CCrCr",
    "CCrrr",
    "rrrrr",
    "CCrCr",
    "CCrCr",
    "rrrar",
    "ddddd",
    "rrrrr",
    "rrrrr",
    "rrrCr",
)
_STAGING_SLIPPED: tuple[str, ...] = (
    "CCrar",
    "CCrar",
    "CCrar",
    "CCrar",
    "aaaaa",
    "CCrar",
    "rrrrr",
    "aaaaa",
)


@pytest.mark.parametrize(
    ("row", "staging"), list(zip(_RATIO_ROWS, _STAGING_RATIO, strict=True)), ids=str
)
def test_what_costs_a_try_is_what_cost_one_on_staging(row: tuple[str, str], staging: str) -> None:
    """The expected letters were produced by running ``_cells`` over these rows
    with ``engine.py`` as on origin/staging at 47889df2. Six rows then changed
    with the owner's decision that a wrong fraction costs a try (2026-12-24)."""
    script, state = _at_value(_RATIO)

    assert _cells(script, state, *row, "") == staging


@pytest.mark.parametrize(
    ("row", "staging"), list(zip(_SLIPPED_ROWS, _STAGING_SLIPPED, strict=True)), ids=str
)
def test_after_a_slip_what_costs_a_try_is_what_cost_one_on_staging(
    row: tuple[str, str], staging: str
) -> None:
    """Expected letters from origin/staging at 47889df2, as above."""
    script, state = _slipped()
    unit = "Pa" if "kPa" not in row[0] else "kPa"

    assert _cells(script, state, *row, unit) == staging


_TYPED = st.text(alphabet="0123456789 /.,-+*^()=eEkPaimnhalfstqr", max_size=24)


@given(message=_TYPED, number=_TYPED, unit=st.sampled_from(("", "kPa", "m/s", "%", "zz")))
@example(message="one and a half", number="0.5", unit="")
@example(message="1 1/2", number="1/0", unit="kPa")
@settings(max_examples=200, deadline=None)
def test_a_judges_same_never_costs_a_try(message: str, number: str, unit: str) -> None:
    script, state = _at_value(_RATIO)

    result = _answer(script, state, message, _item(number, "same", message, unit=unit))

    assert not result.miss


@pytest.mark.parametrize("number", ["1/2", "0.5"])
@pytest.mark.parametrize("said", ["same", "different"])
def test_a_long_message_is_verified_without_stalling(number: str, said: Said) -> None:
    """turn.py allows 8000 characters and the quote check runs on the event loop."""
    message = "1" + ".1" * 1950 + " a" + " 1/2" * 990
    assert len(message) == 7863
    judged = JudgeResult(kind="answer", stated=[_item(number, said, "1/2")])

    started = time.perf_counter()
    verify_quotes(judged, message)

    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize(
    "message",
    [
        "both are 1.4",
        "m is 1.4 and the ratio is 1.4",
        "m is about one point four and the ratio is 1.4",
    ],
)
def test_a_check_only_asked_for_more_digits_does_not_stop_the_next_ones_charge(
    message: str,
) -> None:
    """Only an accepted number has satisfied a check, as on staging."""
    script = _rewritten(_builders.fluid_combined(), 0, ("m", _SQRT2, None), ("r", "3.5", None))
    state = _builders.opened(script).state

    result = _answer(
        script,
        state,
        message,
        _item("1.4", "same", message),
        _item("1.4", "different", message, check=1),
    )

    assert [cell.cell for cell in result.cells] == ["digits", "charge"] and result.miss


def test_a_check_accepted_on_the_judges_word_uses_up_its_number() -> None:
    script = _rewritten(_builders.fluid_combined(), 0, ("m", "1.5", None), ("r", "1.5", None))
    state = _builders.opened(script).state
    message = "one and a half"

    result = _answer(
        script,
        state,
        message,
        _item("3/2", "same", message),
        _item("3/2", "same", message, check=1),
    )

    assert result.state.steps[0].met == [0] and not result.miss


@pytest.mark.parametrize(
    ("expected", "unit", "message", "stated_unit"),
    [
        ("1500", "Pa", "one and a half kPa", "kPa"),
        ("1500", "Pa", "1 and a 1/2 kPa", "kPa"),
        ("1500", "Pa", "1 1/2 kPa", "kPa"),
        ("1500", "Pa", "three halves kPa", "kPa"),
        ("1500", "Pa", "one and a half kilopascals", "kilopascals"),
        ("1.5", "$", "$1 1/2", "$"),
        ("1.5", "$", "1 and a 1/2 dollars", "dollars"),
        ("0.5", None, "fifty percent", "percent"),
    ],
)
def test_a_judge_that_repeats_the_students_unit_in_its_number_is_believed(
    expected: str, unit: str | None, message: str, stated_unit: str
) -> None:
    script, state = _at_value(expected, unit)

    result = _answer(script, state, message, _item(message, "same", message, unit=stated_unit))

    assert result.closed_steps == (1,) and not result.miss
    if message.endswith(stated_unit):  # the stored value then holds its unit once
        assert result.state.steps[1].reported["r"].text == message


@pytest.mark.parametrize(
    ("message", "number", "quote"),
    [
        ("so 1.5", "one and a half", "so 1.5"),  # a number code cannot read
        ("so 1.5", "1.5", "the value is 1.5"),  # a quote that is not in the message
        ("so 1.5", "one and a half", "the value is 1.5"),
    ],
)
def test_one_restated_value_does_not_meet_two_checks(message: str, number: str, quote: str) -> None:
    script = _rewritten(_builders.fluid_combined(), 0, ("m", "1.5", None), ("r", "1.5", None))
    state = _builders.opened(script).state

    result = _answer(
        script,
        state,
        message,
        _item(number, "same", quote),
        _item(number, "same", quote, check=1),
    )

    assert len(result.state.steps[0].met) <= 1 and not result.miss
