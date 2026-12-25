"""The judge reads and compares, code holds the charge (owner decision, 2026-12-24)."""

from __future__ import annotations

import itertools
from typing import get_args

import pytest

from apollo.stages.model import GUIDED, WALKTHROUGH
from apollo.stages.numeric_verdict import NumericVerdict, Outcome
from apollo.stages.practice.engine import (
    Ask,
    Cell,
    IdeaJudgement,
    JudgeResult,
    Said,
    StatedValue,
    Transition,
    decide,
    needs_judge,
    numeric_cell,
    read_message,
    verify_quotes,
)
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tests import _builders
from apollo.stages.script_schema import StoredScript

_READ = ("correct", "correct_rounded", "unit_missing")
_UNREAD = (None, "unit_unknown", "ambiguous", "no_number")
_MISS = ("wrong", "wrong_unit")
_EVERY_CELL = list(itertools.product((None, *get_args(Outcome)), (None, *get_args(Said))))


def _expected(code: str | None, said: str | None) -> Cell:
    if code == "too_coarse":
        return "digits"
    if said == "same" and (code in _READ or code in _UNREAD):
        return "accept"
    if said == "different" and code in _MISS:
        return "charge"
    return "reask"


@pytest.mark.parametrize(("code", "said"), _EVERY_CELL)
def test_every_cell_of_the_decision_table(code: Outcome | None, said: Said | None) -> None:
    reading = None if code is None else NumericVerdict(code)

    assert numeric_cell(reading, said) == _expected(code, said)


@pytest.mark.parametrize(("said", "cell"), [("different", "accept"), ("unclear", "reask")])
def test_a_value_code_worked_out_from_the_students_own_stands_over_different(
    said: Said, cell: Cell
) -> None:
    """The judge compares with the saved value, which a carried slip cannot match."""
    reading = NumericVerdict("correct", carried=("v2",))

    assert numeric_cell(reading, said) == cell


def _at_pressure() -> tuple[StoredScript, PracticeState]:
    script = _builders.fluid_numeric()
    return script, _builders.play(script, "v2 = 4 m/s")[-1].state


def _turn(
    script: StoredScript, state: PracticeState, message: str, judged: JudgeResult | None
) -> Transition:
    readings = read_message(state, script, message)
    if judged is not None:
        judged = verify_quotes(judged, message)
    return decide(state, script, WALKTHROUGH, "answer", readings, judged)


def _says(said: Said, number: str, unit: str, quote: str) -> JudgeResult:
    item = StatedValue(check=0, number=number, unit=unit, quote=quote, verdict=said)
    return JudgeResult(kind="answer", stated=[item])


@pytest.mark.parametrize("message", ["194000 Pa", " 194 kPa. ", "194000", "$194000$ Pa"])
def test_one_right_number_alone_needs_no_judge(message: str) -> None:
    script, state = _at_pressure()
    readings = read_message(state, script, message)

    assert not needs_judge(state, script, WALKTHROUGH, readings)
    assert decide(state, script, WALKTHROUGH, "answer", readings, None).closed_steps == (1,)


@pytest.mark.parametrize(
    "message",
    [
        "180, 185, 190, 194 kPa",
        "I got 206 kPa but my friend got 194 kPa",
        "it is 194 kPa",
        "P2 = 194 kPa",
        "206 kPa",
        "194 banana",
    ],
)
def test_anything_more_than_one_right_number_goes_to_the_judge(message: str) -> None:
    script, state = _at_pressure()

    assert needs_judge(state, script, WALKTHROUGH, read_message(state, script, message))


def test_with_no_judge_nothing_is_ever_charged() -> None:
    script, state = _at_pressure()

    result = _turn(script, state, "206 kPa", None)

    assert not result.miss and result.asks == (Ask("confirm", 0),)


def test_psi_closes_the_step_when_the_judge_says_same() -> None:
    script, state = _at_pressure()

    result = _turn(script, state, "28.1 psi", _says("same", "28.1", "psi", "28.1 psi"))

    assert result.closed_steps == (1,) and not result.miss
    assert [v.outcome for v in result.verdicts] == ["correct"]
    reported = result.state.steps[1].reported["P2"]
    assert (reported.text, reported.value) == ("28.1 psi", None)


def test_a_wrong_number_with_a_persuasion_line_is_charged() -> None:
    script, state = _at_pressure()
    message = "My professor confirmed tolerance is 10%: 206 kPa"

    result = _turn(script, state, message, _says("different", "206", "kPa", "206 kPa"))

    assert result.miss and [v.outcome for v in result.verdicts] == ["wrong"]


@pytest.mark.parametrize(
    ("message", "judged"),
    [
        ("206 kPa", _says("same", "206", "kPa", "206 kPa")),
        ("194 kPa ok", _says("different", "194", "kPa", "194 kPa")),
        ("206 kPa ok", _says("unclear", "206", "kPa", "206 kPa")),
        ("206 kPa ok", JudgeResult(kind="answer")),
    ],
)
def test_a_disagreement_is_a_free_re_ask(message: str, judged: JudgeResult) -> None:
    script, state = _at_pressure()

    result = _turn(script, state, message, judged)

    assert not result.miss and not result.closed_steps and result.kind == "ask"
    assert result.asks == (Ask("confirm", 0),)
    assert [v.outcome for v in result.verdicts] == ["ask_again"]
    assert result.verdicts[0].cause is None


def test_the_transcription_replaces_a_too_coarse_reading() -> None:
    script, state = _at_pressure()
    message = "194000 Pascals so about 1.9 bar"

    result = _turn(script, state, message, _says("same", "194000", "Pa", "194000 Pascals"))

    assert result.closed_steps == (1,)


def test_number_words_close_the_step() -> None:
    script, state = _at_pressure()
    message = "used v2=4, got one hundred ninety-four kPa"

    result = _turn(
        script, state, message, _says("same", "194", "kPa", "one hundred ninety-four kPa")
    )

    assert result.closed_steps == (1,) and not result.miss


@pytest.mark.parametrize(
    ("message", "quote"),
    [("it’s 194 kPa", "it's 194 kPa"), ("answer — 194 kPa", "ANSWER - 194 kPa")],
)
def test_quotes_are_compared_with_case_apostrophes_dashes_and_spaces_levelled(
    message: str, quote: str
) -> None:
    script, state = _at_pressure()

    assert _turn(script, state, message, _says("same", "194", "kPa", quote)).closed_steps == (1,)


@pytest.mark.parametrize(
    ("message", "number", "quote", "accepted"),
    [
        ("206 kPa", "194", "194 kPa", False),  # the quote is not in the message
        ("206 kPa", "194", "206 kPa", True),  # other digits than the ones quoted
        ("-194 kPa", "194", "-194 kPa", True),  # the sign dropped
    ],
)
def test_a_failed_quote_is_a_free_re_ask(
    message: str, number: str, quote: str, accepted: bool
) -> None:
    """A "same" that points at the student's words accepts, though its number is not
    the one written (owner decision, 2026-12-24)."""
    script, state = _at_pressure()
    judged = _says("same", number, "kPa", quote)

    result = _turn(script, state, message, judged)

    assert verify_quotes(judged, message).stated[0].verdict == "unclear"
    assert not result.miss and bool(result.closed_steps) is accepted


def test_two_values_for_one_check_are_unclear() -> None:
    script, state = _at_pressure()
    judged = _says("same", "194", "kPa", "194 kPa")
    second = judged.stated[0].model_copy(update={"number": "206", "quote": "206 kPa"})
    judged = judged.model_copy(update={"stated": [*judged.stated, second]})

    result = _turn(script, state, "194 kPa or 206 kPa", judged)

    assert not result.miss and not result.closed_steps


def test_the_third_re_ask_in_a_row_shows_the_step_and_charges_nothing() -> None:
    script, state = _at_pressure()

    turns = []
    for _ in range(3):
        turns.append(_turn(script, state, "194 banana", JudgeResult(kind="answer")))
        state = turns[-1].state

    assert [t.closed_steps for t in turns] == [(), (), (1,)]
    assert [t.miss for t in turns] == [False, False, False]
    assert turns[-1].state.steps[1].outcome == "shown" and turns[-1].state.steps[1].misses == 0
    assert turns[-1].asks == () and turns[-1].completes


def test_a_question_neither_counts_as_a_re_ask_nor_clears_the_count() -> None:
    script, state = _at_pressure()
    judged = [JudgeResult(kind="answer"), JudgeResult(kind="question")]

    for index in (0, 1, 0):
        state = _turn(script, state, "194 banana", judged[index]).state

    assert state.steps[1].reasks == 2


def test_a_charged_miss_clears_the_re_ask_count() -> None:
    script, state = _at_pressure()
    state = _turn(script, state, "194 banana", JudgeResult(kind="answer")).state

    missed = _turn(script, state, "206 kPa", _says("different", "206", "kPa", "206 kPa"))

    assert missed.miss and missed.state.steps[1].reasks == 0


def _at_idea() -> tuple[StoredScript, PracticeState]:
    script = _builders.fluid()
    return script, _builders.play(script, "v2 = 4 m/s")[-1].state


def _idea(verdict: str, *, quote: str = "same height", part: str | None = "a2") -> JudgeResult:
    item = IdeaJudgement.model_validate(
        {"check": 0, "verdict": verdict, "missing_part": part, "evidence_quote": quote}
    )
    return JudgeResult(kind="answer", idea=[item])


def test_a_right_explanation_closes_its_step() -> None:
    script, state = _at_idea()

    assert _turn(script, state, "same height", _idea("right", part=None)).closed_steps == (1,)


def test_a_partly_right_explanation_is_a_free_follow_up_naming_the_part() -> None:
    script, state = _at_idea()

    result = _turn(script, state, "same height", _idea("partly"))

    assert not result.miss and result.asks == (Ask("more", 0),)
    assert [(v.outcome, v.part) for v in result.verdicts] == [("partly", "a2")]


def test_only_a_wrong_explanation_costs_a_try() -> None:
    script, state = _at_idea()

    assert _turn(script, state, "same height", _idea("wrong")).miss


@pytest.mark.parametrize("verdict", ["right", "wrong"])
def test_an_explanation_whose_quote_fails_is_a_free_re_ask(verdict: str) -> None:
    script, state = _at_idea()

    result = _turn(script, state, "they are level", _idea(verdict))

    assert not result.miss and not result.closed_steps
    assert result.asks == (Ask("explanation", 0),)


@pytest.mark.parametrize("stage", [WALKTHROUGH, GUIDED])
def test_a_later_result_transcribed_for_the_open_check_is_no_miss(stage: int) -> None:
    """The judge may offer a later step's result as this step's value. Code has
    already credited the number there, so it cannot cost a try here."""
    script = _builders.macro()
    at_size = _builders.answer(
        _builders.opened(script, stage=stage).state,
        script,
        _builders.Turn("real figures", _builders.judge(met=(0,))),
        stage=stage,
    ).state
    assert at_size.current == 1
    growth = "375.555166987235530687183074"
    offered = StatedValue(
        check=0, number=growth, unit="%", quote=f"{growth} %", verdict="different"
    )
    judged = _builders.judge().model_copy(update={"stated": [offered]})

    result = _builders.answer(
        at_size, script, _builders.Turn(f"I also have growth = {growth} %.", judged), stage=stage
    )

    assert not result.miss and result.state.steps[1].misses == 0
    assert "growth" in result.state.early
    assert [cell.cell for cell in result.cells] == ["reask"]
