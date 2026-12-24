"""Every Walkthrough transition is decided by code (contracts 6.5)."""

from __future__ import annotations

import logging

import pytest

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.engine import (
    Action,
    Ask,
    AskWhat,
    IdeaJudgement,
    JudgeResult,
    Transition,
    decide,
    needs_judge,
    read_message,
    refuse,
    verify_quotes,
)
from apollo.stages.practice.state import TURN_LIMIT, PracticeState, StepState
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.tests._builders import Turn, agreeing, judge


def _step(result: Transition, index: int = 0) -> StepState:
    return result.state.steps[index]


def _state(script_name: str, *messages: Turn | str) -> PracticeState:
    return build.play(getattr(build, script_name)(), *messages)[-1].state


def test_open_enters_the_first_step_and_counts_no_turn() -> None:
    result = build.opened(build.fluid())

    assert (result.kind, result.entered_step, result.say_mistake) == ("open", 0, 0)
    assert (result.state.current, result.state.turns, result.miss) == (0, 0, False)
    assert _step(result).mistake_said and not result.completes


def test_right_answer_closes_the_step_as_own_and_enters_the_next() -> None:
    last = build.play(build.fluid_numeric(), "v2 = 4 m/s")[-1]

    assert (last.closed_steps, last.entered_step, last.kind) == ((0,), 1, "feedback")
    assert _step(last).outcome == "own" and not _step(last).retried
    assert last.state.done_steps == [0] and last.state.current == 1
    assert _step(last).reported["v2"].value == "4"
    assert [v.outcome for v in last.verdicts] == ["correct"]


def test_second_try_success_is_own_and_retried() -> None:
    last = build.play(build.fluid_numeric(), "5 m/s", "4 m/s")[-1]

    assert (_step(last).outcome, _step(last).retried, _step(last).misses) == ("own", True, 1)
    assert last.state.summary.hinted_or_retried == 1


def test_the_last_closed_step_completes_the_problem() -> None:
    last = build.play(build.fluid_numeric(), "4 m/s", "194000 Pa")[-1]

    assert last.completes and last.entered_step is None
    assert last.state.current is None and last.state.done_steps == [0, 1]
    assert last.state.turns == 2


def test_numeric_miss_only_created_by_code() -> None:
    """The judge can remove a numeric miss; no judge result can make one."""
    script = build.fluid_numeric()
    state = build.opened(script).state

    right = read_message(state, script, "4 m/s")
    claimed_wrong = agreeing(judge(), read_message(state, script, "5 m/s"))
    assert not decide(state, script, WALKTHROUGH, "answer", right, claimed_wrong).miss

    wrong = read_message(state, script, "5 m/s")
    assert needs_judge(state, script, WALKTHROUGH, wrong), "the judge runs before a miss"
    assert decide(state, script, WALKTHROUGH, "answer", wrong, claimed_wrong).miss
    assert not decide(state, script, WALKTHROUGH, "answer", wrong, judge("question")).miss
    assert not decide(state, script, WALKTHROUGH, "answer", wrong, judge("off_topic")).miss


def test_accepting_verdict_without_verbatim_quote_is_downgraded() -> None:
    """Rule 8: the judge's word counts only with the student's own words behind it."""
    result = JudgeResult(
        kind="answer",
        idea=[
            IdeaJudgement(check=0, verdict="right", evidence_quote="both sections are level"),
            IdeaJudgement(check=1, verdict="right", evidence_quote="the heights cancel"),
            IdeaJudgement(check=2, verdict="right", evidence_quote="  "),
        ],
        gave_reason=True,
        reason_quote="because it is horizontal",
    )

    checked = verify_quotes(result, "Since both sections\nare level, rho g h drops.")

    assert [item.verdict for item in checked.idea] == ["right", "unclear", "unclear"]
    assert not checked.gave_reason
    assert verify_quotes(result, "yes, because it is horizontal").gave_reason


def test_question_containing_a_number_is_not_a_miss() -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state

    result = build.answer(
        state, script, Turn("is it 3.6 m/s because of the ratio?", judge("question"))
    )

    assert (result.kind, result.miss, result.asks) == ("question", False, ())
    assert result.state.steps[0].misses == 0 and result.state.steps[0].reported == {}
    assert result.state.turns == 1


def test_a_typed_hint_request_is_a_question_and_spends_nothing() -> None:
    script = build.fluid_numeric()

    result = build.answer(
        build.opened(script).state, script, Turn("can I have a hint?", judge("hint_request"))
    )

    assert (result.kind, result.miss, result.state.hints_used) == ("question", False, 0)


def test_off_topic_is_declined_without_a_miss() -> None:
    script = build.fluid_numeric()

    result = build.answer(
        build.opened(script).state, script, Turn("write my essay", judge("off_topic"))
    )

    assert (result.kind, result.miss, result.asks) == ("decline", False, ())


@pytest.mark.parametrize("message", ["I don't know", "just give me the answer", "asdf"])
def test_giving_up_is_a_miss(message: str) -> None:
    script = build.fluid_numeric()

    result = build.answer(build.opened(script).state, script, Turn(message, judge("give_up")))

    assert result.miss and result.asks == ()


def test_giving_up_on_a_symbolic_step_is_a_miss() -> None:
    """An unreadable answer is asked again; a student giving up is not."""
    state = _state("ibp", Turn("u = x because it gets simpler", judge(met=[0])))

    result = build.answer(state, build.ibp(), Turn("no clue", judge("give_up")))

    assert result.miss and result.asks == ()


def test_an_answer_with_no_number_is_asked_for_the_value() -> None:
    script = build.fluid_numeric()

    result = build.answer(build.opened(script).state, script, "it speeds up")

    assert (result.kind, result.miss, result.asks) == ("ask", False, (Ask("value", 0),))


@pytest.mark.parametrize(
    "message, outcome, what",
    [
        ("4 furlongs", "unit_unknown", "unit"),
        ("2 m/s times 2, so maybe 4 or 7", "ambiguous", "which_number"),
        ("2e5 Pa", "too_coarse", "digits"),
    ],
)
def test_half_read_answer_is_asked_again_and_never_a_miss(
    message: str, outcome: str, what: AskWhat
) -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state
    if what == "digits":
        state = build.answer(state, script, "4 m/s").state

    readings = read_message(state, script, message)
    result = decide(state, script, WALKTHROUGH, "answer", readings, judge("give_up"))

    assert [v.outcome for v in result.verdicts] == [outcome]
    assert not result.miss and result.asks == (Ask(what, 0),) and result.kind == "ask"
    assert result.state.steps[state.current or 0].reported == {}


def test_second_miss_closes_step_as_shown_and_enters_next() -> None:
    first, second = build.play(build.fluid_numeric(), "5 m/s", "6 m/s")[1:]

    assert first.miss and first.closed_steps == () and first.entered_step is None
    assert second.miss and second.closed_steps == (0,) and second.entered_step == 1
    assert _step(second).outcome == "shown" and second.state.done_steps == [0]
    assert second.asks == ()


def test_early_value_closes_later_step_without_a_miss() -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state

    early = build.answer(state, script, "P2 = 194000 Pa")
    assert not early.miss and early.state.current == 0
    assert [v.outcome for v in early.verdicts] == ["early"]
    assert early.state.early["P2"].value == "194000" and early.state.early["P2"].turn_index == 1

    done = build.answer(early.state, script, "4 m/s")
    assert done.closed_steps == (0, 1) and done.completes
    assert _step(done, 1).outcome == "own" and _step(done, 1).reported["P2"].value == "194000"
    assert done.state.early == {}


def test_both_values_in_one_message_close_both_steps() -> None:
    last = build.play(build.fluid_numeric(), "v2 = 4 m/s and P2 = 194000 Pa")[-1]

    assert last.closed_steps == (0, 1) and last.completes and not last.miss


def test_quoting_a_given_is_not_an_early_result() -> None:
    """A number counts early only for a result the message names or answers with."""
    last = build.play(build.fluid_numeric(), "using v1 = 2 m/s, v2 = 4 m/s")[-1]

    assert last.closed_steps == (0,) and last.state.early == {}


@pytest.mark.parametrize("message", ["P2 = 194000 Pa", "194000 Pa"])
def test_value_for_another_check_of_the_step_is_credited(message: str) -> None:
    script = build.fluid_combined()

    result = build.answer(build.opened(script).state, script, message)

    assert result.state.steps[0].met == [1] and not result.miss
    assert result.state.steps[0].reported["P2"].value == "194000"


@pytest.mark.parametrize("script_name", ["fluid_combined", "fluid_numeric"])
def test_two_unlabelled_results_are_both_credited(script_name: str) -> None:
    last = build.play(getattr(build, script_name)(), "4 m/s and 194000 Pa")[-1]

    reported = {s: v.value for step in last.state.steps for s, v in step.reported.items()}
    assert reported == {"v2": "4", "P2": "194000"} and not last.miss


def test_an_unlabelled_value_for_one_check_is_no_miss_on_the_other() -> None:
    script = build.fluid_combined()
    state = build.opened(script).state

    result = build.answer(state, script, "4 m/s")
    again = build.answer(result.state, script, "4 m/s")

    assert result.state.steps[0].met == [0] and not result.miss
    assert not again.miss and Ask("value", 1) in again.asks


def test_wrong_number_next_to_a_met_check_is_a_miss() -> None:
    script = build.fluid_combined()

    result = build.answer(build.opened(script).state, script, "v2 = 4 m/s, P2 = 150000 Pa")

    assert result.state.steps[0].met == [0] and result.miss
    assert result.state.steps[0].misses == 1
    assert result.state.steps[0].reported["P2"].value == "150000"


def test_unmet_idea_is_no_miss_when_the_message_made_other_progress() -> None:
    script = build.fluid_combined()

    result = build.answer(build.opened(script).state, script, Turn("v2 = 4 m/s", judge(unmet=[2])))

    assert result.state.steps[0].met == [0] and not result.miss


def test_unmet_idea_with_no_other_progress_is_a_miss_with_its_part() -> None:
    state = _state("fluid", "4 m/s")

    wrong = JudgeResult(
        kind="answer",
        idea=[IdeaJudgement(check=0, verdict="wrong", missing_part="a2", evidence_quote="x")],
    )
    result = build.answer(state, build.fluid(), Turn("the pressure drops", wrong))

    assert result.miss
    assert [(v.outcome, v.part) for v in result.verdicts] == [("unmet", "a2")]


def test_a_met_idea_closes_its_step() -> None:
    state = _state("fluid", "4 m/s")

    result = build.answer(state, build.fluid(), Turn("same height", judge(met=[0])))

    assert result.closed_steps == (1,) and result.entered_step == 2


def test_an_open_idea_check_needs_the_judge() -> None:
    state = _state("fluid", "4 m/s")

    assert needs_judge(state, build.fluid(), WALKTHROUGH, read_message(state, build.fluid(), "x"))


def test_a_right_number_alone_needs_no_judge() -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state

    assert not needs_judge(state, script, WALKTHROUGH, read_message(state, script, "4 m/s"))


def test_carried_slip_is_not_charged_twice() -> None:
    """A wrong v2 is one miss; the pressure computed from it is then accepted."""
    script = build.fluid_numeric()
    shown = build.play(script, "3 m/s", "3 m/s")[-1]
    assert _step(shown).outcome == "shown"

    # P1 + rho*(v1**2 - 3**2)/2
    result = build.answer(shown.state, script, "197500 Pa")

    assert not result.miss and result.completes
    assert result.verdicts[0].carried == ("v2",)


def test_a_wrong_unit_is_a_miss_that_stores_no_value() -> None:
    script = build.fluid_numeric()

    result = build.answer(build.opened(script).state, script, "4 Pa")

    assert result.miss and result.verdicts[0].cause == "units"
    assert result.state.steps[0].reported == {}


def test_usual_mistake_said_once_at_step_entry() -> None:
    said = [t.say_mistake for t in build.play(build.fluid_numeric(), "5 m/s", "4 m/s", "1 Pa")]

    assert said == [0, None, 1, None]


def test_unreadable_symbolic_never_misses() -> None:
    state = _state("ibp", Turn("u = x because it gets simpler", judge(met=[0])))
    script = build.ibp()

    unmet = build.answer(state, script, Turn("e to the x I think", judge(unmet=[0])))
    assert (unmet.miss, unmet.asks) == (False, (Ask("plain_form", 0),))
    assert unmet.verdicts[0].outcome == "unreadable"

    met = build.answer(state, script, Turn("e to the x I think", judge(met=[0])))
    assert met.closed_steps == (1,) and met.verdicts[0].outcome == "unverified"


def test_a_readable_symbolic_answer_is_judged_by_code() -> None:
    state = _state("ibp", Turn("u = x because it gets simpler", judge(met=[0])))
    script = build.ibp()

    assert build.answer(state, script, "v = e^x").closed_steps == (1,)
    assert build.answer(state, script, "v = x^2").miss


@pytest.mark.parametrize(
    "action, stage, opened, turns, pending, code",
    [
        ("open", 1, False, 0, False, None),
        ("open", 1, True, 1, False, "action_not_allowed"),
        ("answer", 1, False, 0, False, "action_not_allowed"),
        ("retry", 1, False, 0, True, "action_not_allowed"),
        ("answer", 1, True, 1, False, None),
        ("answer", 1, True, 1, True, None),
        ("hint", 1, True, 1, False, "action_not_allowed"),
        ("more_help", 1, True, 1, False, "action_not_allowed"),
        ("hint", 2, True, 1, False, None),
        ("more_help", 3, True, TURN_LIMIT, False, None),
        ("retry", 1, True, 1, False, "practice_turn_conflict"),
        ("retry", 1, True, 1, True, None),
        ("answer", 1, True, TURN_LIMIT, False, "turn_limit_reached"),
        ("retry", 1, True, TURN_LIMIT, True, "turn_limit_reached"),
        ("hint", 2, True, TURN_LIMIT, False, "turn_limit_reached"),
        ("answer", 1, True, TURN_LIMIT - 1, False, None),
    ],
)
def test_refusals_match_the_action_table(
    action: Action, stage: int, opened: bool, turns: int, pending: bool, code: str | None
) -> None:
    assert refuse(action, stage=stage, opened=opened, turns=turns, pending=pending) == code


@pytest.mark.parametrize("stage", [GUIDED, COACHED])
def test_stages_two_and_three_are_not_built_yet(stage: int) -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state
    readings = read_message(state, script, "4 m/s")

    with pytest.raises(NotImplementedError):
        needs_judge(state, script, stage, readings)
    with pytest.raises(NotImplementedError):
        decide(state, script, stage, "answer", readings, None)


def test_each_decision_logs_once_without_student_text(caplog: pytest.LogCaptureFixture) -> None:
    script = build.fluid_numeric()
    state = build.opened(script).state

    with caplog.at_level(logging.INFO, logger="apollo.stages.practice.engine"):
        build.answer(state, script, "my secret guess is 4 m/s")

    records = [r.getMessage() for r in caplog.records if r.name.endswith("practice.engine")]
    assert len(records) == 1 and "secret" not in records[0] and "kind=feedback" in records[0]
