"""The model reads the answer, code does the maths: the judge's transcription of
what the student stated is verified by code and judged by code."""

from __future__ import annotations

import pytest

from apollo.stages.practice.engine import (
    JudgeResult,
    Said,
    StatedValue,
    Transition,
    needs_judge,
    read_message,
    verify_quotes,
)
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tests import _builders
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.script_schema import StoredScript


def _at_pressure() -> tuple[StoredScript, PracticeState]:
    script = _builders.fluid_numeric()
    return script, _builders.play(script, "v2 = 4 m/s")[-1].state


def _at_change() -> tuple[StoredScript, PracticeState]:
    script = _builders.macro()
    first = Turn("output changed, prices did not", _builders.judge(met=[0]))
    return script, _builders.play(script, first)[-1].state


def _answer(
    script: StoredScript, state: PracticeState, message: str, *stated: StatedValue
) -> Transition:
    judged = verify_quotes(JudgeResult(kind="answer", stated=list(stated)), message)
    return _builders.answer(state, script, Turn(message, judged))


def _stated(number: str, unit: str, quote: str, said: Said = "same") -> StatedValue:
    return StatedValue(check=0, number=number, unit=unit, quote=quote, verdict=said)


@pytest.mark.parametrize(
    ("message", "unit"),
    [
        ("194 in kPa", "kPa"),
        ("194 (kPa)", "kPa"),
        ("in kPa: 194", "kPa"),
        ("194 kilo pascals", "kPa"),
    ],
)
def test_a_spelling_the_reader_cannot_parse_closes_its_step_with_no_miss(
    message: str, unit: str
) -> None:
    script, state = _at_pressure()

    result = _answer(script, state, message, _stated("194", unit, message))

    assert result.closed_steps == (1,)
    assert not result.miss


def test_a_currency_answer_with_a_bracketed_scale_closes_its_step() -> None:
    script, state = _at_change()
    message = "$10,739 (billions)"

    result = _answer(script, state, message, _stated("10,739", "billion", message))

    assert result.closed_steps == (1,)
    assert not result.miss


def test_a_wrong_stated_value_is_still_a_miss() -> None:
    script, state = _at_pressure()

    result = _answer(script, state, "206 kPa", _stated("206", "kPa", "206 kPa", "different"))

    assert result.miss
    assert not result.closed_steps


@pytest.mark.parametrize(
    ("message", "item"),
    [
        ("206", _stated("194", "kPa", "194 kPa")),  # quote not in the message
        ("206 kPa", _stated("194", "kPa", "206 kPa")),  # other digits than the ones quoted
        ("1194 kPa", _stated("194", "kPa", "194 kPa")),  # quote cut out of a longer number
        ("194", _stated("194", "kPa", "194")),  # a unit added to a bare number
        ("P2 = 194", _stated("194", "kPa", "P2 = 194")),  # backed only by the symbol
        ("-194 kPa", _stated("194", "kPa", "-194 kPa")),  # the sign dropped
        ("1.94e5 Pa", _stated("1.94", "Pa", "1.94e5 Pa")),  # the exponent dropped
        ("388/2 kPa", _stated("388", "kPa", "388/2 kPa")),  # half of a fraction
        ("194 kPa", _stated("97*2", "kPa", "194 kPa")),  # not a plain number
    ],
)
def test_a_stated_value_that_is_not_what_was_written_is_unclear_and_free(
    message: str, item: StatedValue
) -> None:
    script, state = _at_pressure()

    judged = verify_quotes(JudgeResult(kind="answer", stated=[item]), message)

    assert [(read.number, read.verdict) for read in judged.stated] == [("", "unclear")]
    assert not _answer(script, state, message, item).miss


def test_a_right_value_alone_stands_whatever_the_judge_states() -> None:
    script, state = _at_pressure()

    result = _answer(script, state, "194000 Pa", _stated("5", "kPa", "5 kPa", "different"))

    assert result.closed_steps == (1,)


def test_the_value_of_a_met_check_is_not_charged_against_another() -> None:
    script = _builders.fluid_combined()
    state = _builders.play(script, "v2 = 4 m/s")[-1].state

    result = _answer(
        script,
        state,
        "so 4 m/s",
        StatedValue(check=1, number="4", unit="m/s", quote="4 m/s", verdict="different"),
    )

    assert not result.miss


@pytest.mark.parametrize("message", ["194 or 195 kPa", "194 Pa per furlong"])
def test_an_unit_unknown_or_ambiguous_answer_asks_the_judge(message: str) -> None:
    script, state = _at_pressure()
    readings = read_message(state, script, message)

    assert {v.outcome for v in readings.numeric.values() if v} <= {"unit_unknown", "ambiguous"}
    assert needs_judge(state, script, 1, readings)
