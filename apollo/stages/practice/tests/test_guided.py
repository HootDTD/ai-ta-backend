"""Stage 2, Guided, and dropping down a stage: decided by code (contracts 6.4 and 6.5)."""

from __future__ import annotations

import pytest

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.engine import (
    Action,
    Ask,
    IdeaJudgement,
    JudgeKind,
    JudgeResult,
    StatedValue,
    Transition,
    decide,
    needs_judge,
    read_message,
    refuse,
)
from apollo.stages.practice.state import (
    MAX_REASKS,
    TURN_LIMIT,
    PracticeState,
    StepState,
    build_summary,
)
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.tests._builders import Turn, judge
from apollo.stages.practice.view import practice_view
from apollo.stages.script_schema import StoredScript


def _why(kind: JudgeKind = "answer") -> JudgeResult:
    """A judge result that found the student's reason in their own words."""
    return judge(kind).model_copy(update={"gave_reason": True, "reason_quote": "x"})


def _open(script: StoredScript) -> PracticeState:
    return build.opened(script, stage=GUIDED).state


def _say(state: PracticeState, script: StoredScript, turn: Turn | str) -> Transition:
    return build.answer(state, script, turn, stage=GUIDED)


def _act(
    state: PracticeState, script: StoredScript, action: Action, stage: int = GUIDED
) -> Transition:
    return decide(state, script, stage, action, None, None)


def _step(result: Transition, index: int = 0) -> StepState:
    return result.state.steps[index]


def test_open_enters_the_first_step_without_the_usual_mistake() -> None:
    result = build.opened(build.fluid_numeric(), stage=GUIDED)

    assert (result.kind, result.stage, result.entered_step) == ("open", GUIDED, 0)
    assert result.say_mistake is None and not _step(result).mistake_said


def test_right_number_without_a_reason_is_asked_why_and_is_no_miss() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, "4 m/s")

    assert (result.kind, result.miss, result.asks) == ("ask", False, (Ask("reason", 0),))
    assert result.closed_steps == () and result.state.current == 0
    assert _step(result).needs_reason and _step(result).met == [0]
    assert _step(result).reported["v2"].value == "4" and _step(result).misses == 0


def test_a_reason_on_a_later_turn_closes_the_step() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "4 m/s").state

    result = _say(state, script, Turn("the same water goes through both", _why()))

    assert result.closed_steps == (0,) and result.entered_step == 1
    assert (_step(result).outcome, _step(result).reason_ok) == ("own", True)
    assert not _step(result).needs_reason and not result.miss


def test_a_reason_with_the_right_number_closes_the_step_at_once() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, Turn("4 m/s since mass is kept", _why()))

    assert result.closed_steps == (0,) and _step(result).outcome == "own"


def test_a_reason_given_before_the_number_is_remembered() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, Turn("the flow is steady", _why())).state
    assert state.steps[0].reason_ok

    result = _say(state, script, "4 m/s")

    assert result.closed_steps == (0,)


@pytest.mark.parametrize("owed", [True, False])
def test_a_reason_inside_a_question_is_kept_and_closes_a_step_that_owed_it(owed: bool) -> None:
    script = build.fluid_numeric()
    state = _open(script)
    if owed:
        state = _say(state, script, "4 m/s").state

    result = _say(state, script, Turn("is it because mass is kept?", _why("question")))

    assert _step(result).reason_ok and not result.miss
    assert result.closed_steps == ((0,) if owed else ())
    assert result.kind == ("feedback" if owed else "question")


def test_a_reason_is_still_needed_of_the_judge_until_it_is_given() -> None:
    script = build.fluid_numeric()
    state = _open(script)
    readings = read_message(state, script, "4 m/s")

    assert needs_judge(state, script, GUIDED, readings)
    reasoned = _say(state, script, Turn("the flow is steady", _why())).state
    assert not needs_judge(reasoned, script, GUIDED, read_message(reasoned, script, "4 m/s"))


def test_a_met_idea_counts_as_the_reason() -> None:
    script = build.fluid()
    state = _say(_open(script), script, Turn("4 m/s, same flow", _why())).state

    result = _say(state, script, Turn("both sections are level", judge(met=[0])))

    assert result.closed_steps == (1,) and _step(result, 1).reason_ok


def test_giving_up_when_asked_why_is_a_miss_and_two_show_the_step() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "4 m/s").state

    first = _say(state, script, Turn("no idea why", judge("give_up")))
    second = _say(first.state, script, Turn("still no idea", judge("give_up")))

    assert first.miss and first.asks == () and first.hint_given is None
    assert first.offer == "more_help" and _step(first).hints == 0
    assert second.closed_steps == (0,) and _step(second).outcome == "shown"


def test_first_miss_gives_the_nudge_and_second_closes_as_shown() -> None:
    script = build.fluid_numeric()

    first = _say(_open(script), script, "5 m/s")
    second = _say(first.state, script, "6 m/s")

    assert first.miss and (first.hint_given, first.hint_step) == ("nudge", 0)
    assert _step(first).nudged and not _step(first).formula_revealed
    assert (_step(first).hints, first.state.hints_used, first.offer) == (1, 1, None)
    assert second.miss and second.hint_given is None
    assert second.closed_steps == (0,) and _step(second).outcome == "shown"
    assert second.state.hints_used == 1


def test_a_step_solved_after_a_hint_is_marked_hint() -> None:
    script = build.fluid_numeric()
    missed = _say(_open(script), script, "5 m/s").state

    result = _say(missed, script, Turn("4 m/s by continuity", _why()))

    assert _step(result).outcome == "hint" and _step(result).retried


def test_hint_ladder_is_nudge_then_formula_then_nothing() -> None:
    script = build.fluid_numeric()

    nudge = _act(_open(script), script, "hint")
    formula = _act(nudge.state, script, "hint")
    none = _act(formula.state, script, "hint")

    assert (nudge.kind, nudge.hint_given, nudge.hint_step) == ("hint", "nudge", 0)
    assert (formula.kind, formula.hint_given) == ("hint", "formula")
    assert _step(formula).formula_revealed and formula.state.hints_used == 2
    assert (none.kind, none.hint_given, none.offer) == ("hint_offer", None, "more_help")
    assert none.state.hints_used == 2 and _step(none).hints == 2
    assert not (nudge.miss or formula.miss or none.miss)
    assert none.state.turns == 3 and _step(none).misses == 0


def test_a_hint_is_not_spent_on_a_step_that_only_owes_a_reason() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "4 m/s").state

    result = _act(state, script, "hint")

    assert (result.kind, result.offer, result.state.hints_used) == ("hint_offer", "more_help", 0)


def test_only_the_students_own_words_reveal_the_formula_name() -> None:
    """The judge saying the student named it is not the student naming it."""
    script = build.fluid_numeric()
    claimed = judge().model_copy(update={"named_formula": True})

    result = _say(_open(script), script, Turn("I would use that conservation idea", claimed))

    assert result.chose_formula and not _step(result).formula_revealed


@pytest.mark.parametrize("kind", ["answer", "question"])
def test_student_naming_the_formula_reveals_it_when_a_judge_result_is_present(kind: str) -> None:
    script = build.fluid_numeric()
    state = _open(script)
    message = "do I use Continuity here, v2 = 4 m/s"
    assert read_message(state, script, message).names_formula

    result = _say(state, script, Turn(message, judge("answer" if kind == "answer" else "question")))

    assert _step(result).formula_revealed and _step(result).hints == 0


def test_a_miss_after_the_student_named_the_formula_gives_no_hint() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, "continuity gives 5 m/s")

    assert result.miss and result.hint_given is None and result.state.hints_used == 0


def test_naming_the_formula_in_a_question_reveals_it_and_costs_nothing() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, Turn("what is continuity?", judge("question")))

    assert (result.kind, result.miss) == ("question", False)
    assert _step(result).formula_revealed and result.state.turns == 1


def test_early_value_still_owes_a_reason() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "P2 = 194000 Pa").state

    result = _say(state, script, Turn("4 m/s by continuity of flow", _why()))

    assert result.closed_steps == (0,) and result.entered_step == 1 and not result.completes
    assert _step(result, 1).needs_reason and _step(result, 1).outcome is None
    done = _say(result.state, script, Turn("heights cancel", _why()))
    assert done.closed_steps == (1,) and done.completes


@pytest.mark.parametrize("revealed", [False, True])
def test_typed_hint_request_spends_nothing(revealed: bool) -> None:
    script = build.fluid_numeric()
    state = _open(script)
    if revealed:
        state = _act(_act(state, script, "hint").state, script, "hint").state
    spent = state.hints_used

    result = _say(state, script, Turn("can I have a hint?", judge("hint_request")))

    assert (result.kind, result.miss, result.hint_given) == ("hint_offer", False, None)
    assert result.offer == ("more_help" if revealed else "hint")
    assert result.state.hints_used == spent and _step(result).misses == 0


def test_usual_mistake_said_once_on_the_first_miss() -> None:
    played = build.play(build.fluid_numeric(), "5 m/s", "6 m/s", "1 Pa", stage=GUIDED)

    assert [t.say_mistake for t in played] == [None, 0, None, 1]


def test_more_help_moves_one_stage_down_from_the_current_step() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, Turn("4 m/s by continuity", _why())).state

    result = _act(state, script, "more_help")

    assert (result.kind, result.stage, result.entered_step) == ("drop_down", WALKTHROUGH, 1)
    assert [(d.from_stage, d.to, d.at_step) for d in result.state.dropped] == [(2, 1, 1)]
    assert result.say_mistake == 1 and result.state.done_steps == [0]
    assert (result.state.turns, result.miss, result.completes) == (2, False, False)


def test_more_help_from_coached_moves_to_guided() -> None:
    """Coached has no step in play; the first step not done is where Guided starts."""
    script = build.fluid_numeric()
    state = build.opened(script).state.model_copy(update={"current": None, "done_steps": [0]})
    steps = [
        StepState(outcome="own", met=[0], reason_ok=True),
        StepState(misses=2),
    ]

    result = _act(state.model_copy(update={"steps": steps}), script, "more_help", COACHED)

    assert (result.stage, result.entered_step) == (GUIDED, 1)
    assert result.say_mistake is None and _step(result, 1).misses == 0
    assert _step(result, 1).retried


def test_more_help_keeps_the_miss_for_the_recap() -> None:
    script = build.fluid_numeric()
    missed = _say(_open(script), script, "5 m/s").state

    dropped = _act(missed, script, "more_help")
    assert (_step(dropped).misses, _step(dropped).retried) == (0, True)

    again = build.answer(dropped.state, script, "6 m/s")
    assert _step(again).retried and again.closed_steps == ()
    done = build.answer(again.state, script, "4 m/s")
    assert (_step(done).outcome, _step(done).retried) == ("hint", True)
    assert done.state.summary.hinted_or_retried == 1
    assert done.state.summary == build_summary(done.state)


def test_drop_to_walkthrough_can_finish_the_problem() -> None:
    """No reason is asked in Walkthrough, so a step with every check met closes."""
    script = build.fluid_numeric()
    state = _say(_open(script), script, Turn("4 m/s by continuity", _why())).state
    state = _say(state, script, "194000 Pa").state
    assert state.steps[1].needs_reason
    state = _act(state, script, "hint").state

    result = _act(state, script, "more_help")

    assert result.completes and result.closed_steps == (1,) and result.entered_step is None
    assert (result.state.current, _step(result, 1).outcome) == (None, "own")
    assert not _step(result, 1).needs_reason
    assert [(d.from_stage, d.to, d.at_step) for d in result.state.dropped] == [(2, 1, 1)]


def test_a_dropped_step_that_had_a_hint_closes_as_hint() -> None:
    script = build.fluid_numeric()
    state = _act(_open(script), script, "hint").state
    state = _say(state, script, "4 m/s").state

    result = _act(state, script, "more_help")

    assert _step(result).outcome == "hint" and result.entered_step == 1


@pytest.mark.parametrize("turns", [TURN_LIMIT, TURN_LIMIT - 3, 5])
def test_drop_at_the_turn_limit_leaves_ten_turns(turns: int) -> None:
    script = build.fluid_numeric()
    state = _open(script).model_copy(update={"turns": turns})

    result = _act(state, script, "more_help")

    assert result.state.turns == min(turns + 1, TURN_LIMIT - 10)
    assert (
        refuse("answer", stage=result.stage, opened=True, turns=result.state.turns, pending=False)
        is None
    )


def test_an_unmet_idea_is_a_miss_even_with_a_reason() -> None:
    script = build.fluid()
    state = _say(_open(script), script, Turn("4 m/s, same flow", _why())).state
    missed = IdeaJudgement(check=0, verdict="wrong", evidence_quote="x")
    wrong = _why().model_copy(update={"idea": [missed]})

    result = _say(state, script, Turn("the pressure drops because it speeds up", wrong))

    assert result.miss and result.hint_given == "nudge"


def test_walkthrough_stores_no_reason() -> None:
    script = build.fluid()

    result = build.answer(build.opened(script).state, script, Turn("5 m/s", _why()))

    assert not _step(result).reason_ok and result.hint_given is None
    assert result.offer is None and not result.chose_formula


def _view(state: PracticeState | None, **changes: object) -> dict:  # type: ignore[type-arg]
    arguments: dict[str, object] = {
        "state": state,
        "rev": 4,
        "stage": GUIDED,
        "started_stage": GUIDED,
        "opened": state is not None,
        "finished": False,
        "pending": None,
        "in_flight": False,
    }
    return practice_view(**{**arguments, **changes})  # type: ignore[arg-type]


def test_guided_view_lists_every_step_up_front() -> None:
    script = build.fluid()
    state = _open(script)

    view = _view(state)

    assert [step["name"] for step in view["steps"]] == state.step_names
    assert [step["status"] for step in view["steps"]] == ["current", "todo", "todo"]
    assert (view["next_hint"], view["can_ask_hint"], view["can_drop_down"]) == (
        "nudge",
        True,
        True,
    )
    assert view["hints"] == {"used": 0, "limit": None}


def test_guided_view_offers_each_hint_level_once() -> None:
    script = build.fluid_numeric()
    state = _act(_open(script), script, "hint").state
    assert _view(state)["next_hint"] == "formula"

    spent = _view(_act(state, script, "hint").state)
    owed = _view(_say(_open(script), script, "4 m/s").state)

    assert (spent["next_hint"], spent["can_ask_hint"]) == (None, False)
    assert (owed["next_hint"], owed["can_ask_hint"]) == (None, False)


def test_a_finished_or_unopened_guided_attempt_offers_nothing() -> None:
    script = build.fluid_numeric()
    done = build.play(script, Turn("4 m/s", _why()), Turn("194000 Pa", _why()), stage=GUIDED)[
        -1
    ].state

    finished = _view(done, finished=True)
    unopened = _view(None)

    for view in (finished, unopened):
        assert (view["next_hint"], view["can_ask_hint"], view["can_drop_down"]) == (
            None,
            False,
            False,
        )
    assert [step["status"] for step in finished["steps"]] == ["own", "own"]


def test_step_list_never_names_another_steps_formula() -> None:
    script = build.fluid()
    steps = list(script.steps)
    steps[0] = steps[0].model_copy(update={"name": "Speed, before Bernoulli"})
    script = script.model_copy(update={"steps": steps})

    view = _view(_open(script))

    assert [step["name"] for step in view["steps"]] == [
        "Step 1",
        script.steps[1].name,
        script.steps[2].name,
    ]


def test_guided_re_asks_show_the_step_without_a_try_and_a_drop_starts_again() -> None:
    script = build.fluid_numeric()
    unsure = judge().model_copy(
        update={"stated": [StatedValue(check=0, number="", quote="", verdict="unclear")]}
    )
    played = build.play(script, *[Turn("5 m/s", unsure)] * (MAX_REASKS + 1), stage=GUIDED)

    stuck, shown = played[-2], played[-1]
    dropped = _act(stuck.state, script, "more_help")

    assert _step(stuck).reasks == MAX_REASKS and _step(stuck).outcome is None
    assert (_step(shown).outcome, _step(shown).misses, shown.miss) == ("shown", 0, False)
    assert _step(dropped).reasks == 0


def test_a_new_reason_is_an_answer_not_a_re_ask() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "5 m/s").state

    result = _say(state, script, Turn("the flow is steady", _why()))

    assert _step(result).reason_ok and _step(result).reasks == 0


def test_a_give_up_that_holds_the_owed_reason_closes_the_step_without_a_miss() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "4 m/s").state

    result = _say(state, script, Turn("I guess mass is kept", _why("give_up")))

    assert result.closed_steps == (0,) and not result.miss
    assert (_step(result).outcome, _step(result).misses) == ("own", 0)


def test_a_named_formula_leaves_a_hint_to_ask_for() -> None:
    """Owner decision, 2026-12-24: placing the values costs a hint, so there is one."""
    script = build.fluid_numeric()
    named = _say(_open(script), script, Turn("is it continuity?", judge("question"))).state
    assert _view(named)["next_hint"] == "nudge"

    hinted = _act(named, script, "hint")

    assert (hinted.hint_given, hinted.state.hints_used) == ("nudge", 1)
    assert _view(hinted.state)["next_hint"] is None
