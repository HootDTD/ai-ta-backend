"""A wrong answer written as a fraction or in words costs a try like a wrong plain
number (owner decision, 2026-12-24 ~22:25)."""

from __future__ import annotations

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.engine import JudgeResult, Said, verify_quotes
from apollo.stages.practice.tests import _builders, _stages
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.practice.tests.test_engine_agreed import (
    _TYPED,
    _answer,
    _at_value,
    _item,
    _two_checks,
)


@pytest.mark.parametrize(
    ("message", "number"),
    [
        ("2/3", "2/3"),
        ("the ratio is 2/3", "2/3"),
        ("two thirds", "2/3"),
        ("two thirds", "0.667"),
        ("it is 2/3", "0.67"),
        ("five halves", "5/2"),
        ("the square root of 3", "sqrt(3)"),
    ],
)
def test_a_wrong_fraction_or_number_in_words_costs_a_try(message: str, number: str) -> None:
    script, state = _at_value("1.5")

    result = _answer(script, state, message, _item(number, "different", message))

    (cell,) = result.cells
    assert (result.miss, cell.cell, cell.said) == (True, "charge", "different")
    assert result.state.steps[1].misses == 1


@pytest.mark.parametrize(
    ("message", "number", "unit", "quote"),
    [
        # code cannot read the judge's number
        ("two thirds", "two thirds", "", "two thirds"),
        ("1 and 1/3", "1 1/3", "", "1 and 1/3"),
        # code reads it as no clear miss
        ("three halves", "3/2", "", "three halves"),
        ("three halves", "1.5", "", "three halves"),
        # the quote is not the student's words
        ("two thirds", "2/3", "", "the ratio is two thirds"),
        # a unit the student did not write
        ("three halves", "3/2", "kPa", "three halves"),
        # code reads the message, or the quote, as right
        ("8/5 is wrong, it is 3/2", "2/3", "", "8/5 is wrong, it is 3/2"),
        ("3/2", "2/3", "", "3/2"),
        # a number that is not the value of what the student wrote
        ("the ratio is 5", "9", "", "the ratio is 5"),
        ("13/2", "1/2", "", "13/2"),
        ("2/3", "0.5", "", "2/3"),
        # "200" does not round "194", though its trailing zeros could be read so
        ("the ratio is 194", "200", "", "the ratio is 194"),
        # the quote reads as right, though the message's last number does not
        ("3/2 then 5", "2/3", "", "3/2"),
        # a fraction cut out of a mixed number or an expression
        ("1 1/2", "1/2", "", "1 1/2"),
        ("one is 2 and 1/2", "1/2", "", "one is 2 and 1/2"),
        ("2/3 + 1", "2/3", "", "2/3 + 1"),
    ],
)
def test_anything_less_than_a_clear_miss_is_still_asked_again(
    message: str, number: str, unit: str, quote: str
) -> None:
    script, state = _at_value("1.5")

    result = _answer(script, state, message, _item(number, "different", quote, unit=unit))

    assert not result.miss and result.state.steps[1].misses == 0


def test_a_unit_the_student_did_not_write_cannot_make_a_right_value_a_miss() -> None:
    script, state = _at_value("1.5", "m")
    item = _item("3/2", "different", "three halves", unit="kg")

    assert not _answer(script, state, "three halves", item).miss


@pytest.mark.parametrize("said", ["unclear", "same"])
def test_only_the_judges_different_charges_a_fraction(said: Said) -> None:
    script, state = _at_value("1.5")

    result = _answer(script, state, "two thirds", _item("2/3", said, "two thirds"))

    assert not result.miss


def test_two_items_for_one_check_still_cost_nothing() -> None:
    script, state = _at_value("1.5")
    items = [_item(n, "different", "2/3 or 5/2") for n in ("2/3", "5/2")]

    assert not _answer(script, state, "2/3 or 5/2", *items).miss


def test_a_fraction_that_satisfied_another_check_is_not_charged() -> None:
    script, state = _two_checks()
    items = (
        _item("4/2", "same", "4/2"),
        _item("4/2", "different", "4/2", check=1),
    )

    result = _answer(script, state, "4/2", *items)

    assert not result.miss and 0 in result.state.steps[0].met


@pytest.mark.parametrize("stage", [WALKTHROUGH, GUIDED])
def test_the_wrong_value_is_kept_for_a_carried_slip(stage: int) -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=stage)
    judged = verify_quotes(
        JudgeResult(kind="answer", stated=[_item("10/2", "different", "ten halves", unit="")]),
        "ten halves",
    )

    result = _stages.say(opened.state, script, stage, "ten halves", judged)

    assert result.miss and result.state.steps[0].reported["v2"].value == "5"


def test_coached_charges_and_speaks_to_a_wrong_fraction_after_a_plan() -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=COACHED)
    planned = _stages.say(opened.state, script, COACHED, "my plan", _stages.plan("reaches"))
    message = "five halves"
    judged = verify_quotes(
        JudgeResult(kind="answer", matched_step=0, stated=[_item("5/2", "different", message)]),
        message,
    )

    result = _builders.answer(planned.state, script, Turn(message, judged), stage=COACHED)

    assert result.miss and result.state.steps[0].misses == 1
    assert [v.outcome for v in result.verdicts] == ["wrong"]


@given(message=_TYPED, number=_TYPED, quote=_TYPED, unit=st.sampled_from(("", "kPa", "%", "zz")))
@example(message="1 1/2", number="1/2", quote="1 1/2", unit="")
@example(message="2/3", number="1/0", quote="2/3", unit="kPa")
@settings(max_examples=300, deadline=None)
def test_no_try_is_charged_on_words_the_student_did_not_write(
    message: str, number: str, quote: str, unit: str
) -> None:
    script, state = _at_value("1.5")

    result = _answer(script, state, message, _item(number, "different", quote, unit=unit))

    if " ".join(quote.casefold().split()) not in " ".join(message.casefold().split()):
        assert not result.miss or message.strip().replace(",", "").replace(" ", "").isdigit()


def test_a_disputed_number_that_costs_nothing_is_as_if_never_read() -> None:
    """ "2" also answers another open check, so it is not charged; the question asked
    is then the one an unread number gets, not "which step"."""
    script, _ = _at_value("1.5")
    opened = _builders.opened(script, stage=COACHED)
    planned = _stages.say(opened.state, script, COACHED, "my plan", _stages.plan("reaches"))

    def turn(said: Said) -> list[str]:
        judged = verify_quotes(
            JudgeResult(kind="answer", matched_step=0, stated=[_item("2", said, "4/2")]), "4/2"
        )
        result = _builders.answer(planned.state, script, Turn("4/2", judged), stage=COACHED)
        assert not result.miss
        return [ask.what for ask in result.asks]

    assert turn("different") == turn("unclear") == ["confirm"]


@pytest.mark.parametrize("number", ["5", "5/2"])
def test_giving_up_with_a_wrong_fraction_costs_what_a_plain_number_does(number: str) -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=COACHED)
    planned = _stages.say(opened.state, script, COACHED, "my plan", _stages.plan("reaches"))
    judged = verify_quotes(
        JudgeResult(kind="give_up", stated=[_item(number, "different", number)]), number
    )

    result = _builders.answer(planned.state, script, Turn(number, judged), stage=COACHED)

    assert result.miss and result.state.steps[0].misses == 1


def test_a_judge_number_too_long_to_read_is_asked_again() -> None:
    """The model writes this number, so an absurd one must not fail the turn."""
    script, state = _at_value("1.5")

    result = _answer(script, state, "the ratio is 5", _item("7" * 60, "different", "ratio is 5"))

    assert not result.miss


def test_a_wrong_fraction_beside_too_few_digits_costs_nothing() -> None:
    script, state = _at_value("1.5")

    result = _answer(script, state, "2/3 so about 2", _item("2/3", "different", "2/3"))

    assert not result.miss
