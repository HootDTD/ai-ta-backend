"""Stage 3, Coached: decided by code (contracts 6.5, spec "Stage 3")."""

from __future__ import annotations

import re
from collections.abc import Sequence

import pytest

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice import tutor
from apollo.stages.practice.coached import open_checks
from apollo.stages.practice.engine import (
    Action,
    Ask,
    IdeaJudgement,
    JudgeKind,
    JudgeResult,
    PlanVerdict,
    Said,
    StatedValue,
    StepReason,
    Transition,
    decide,
    needs_judge,
    read_message,
    verify_quotes,
)
from apollo.stages.practice.state import MAX_REASKS, PracticeState
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.practice.tests._model import turn_context
from apollo.stages.practice.view import practice_view
from apollo.stages.script_schema import StoredNumericCheck, StoredScript


def _as(
    verdict: Said, items: Sequence[tuple[int, str, str]]
) -> tuple[Said, Sequence[tuple[int, str, str]]]:
    return verdict, items


def _judged(
    kind: JudgeKind = "answer",
    *,
    matched: int | None = None,
    stated: Sequence[tuple[int, str, str]] = (),
    right: Sequence[tuple[int, str, str]] = (),
    reasons: Sequence[int] = (),
    met: Sequence[int] = (),
    unmet: Sequence[int] = (),
    verifiable: bool = True,
) -> JudgeResult:
    """A verified judge result, by flat check number. The judge says a ``stated``
    value differs from the saved one and a ``right`` one is the same."""
    return JudgeResult(
        kind=kind,
        matched_step=matched,
        stated=[
            StatedValue(check=k, number=n, unit=u, quote=n, verdict=verdict)
            for verdict, items in (_as("different", stated), _as("same", right))
            for k, n, u in items
        ],
        reasons=[StepReason(step=step, quote="x") for step in reasons],
        idea=[
            *(IdeaJudgement(check=k, verdict="right", evidence_quote="x") for k in met),
            *(IdeaJudgement(check=k, verdict="wrong", evidence_quote="x") for k in unmet),
        ],
        verifiable=verifiable,
    )


def _open(script: StoredScript) -> PracticeState:
    return build.opened(script, stage=COACHED).state


def _say(
    state: PracticeState, script: StoredScript, message: str, result: JudgeResult | None = None
) -> Transition:
    return build.answer(state, script, Turn(message, result or _judged()), stage=COACHED)


def _act(state: PracticeState, script: StoredScript, action: Action) -> Transition:
    return decide(state, script, COACHED, action, None, None)


def _planned(script: StoredScript) -> PracticeState:
    result = _judged().model_copy(update={"plan_verdict": "reaches", "plan_quote": "x"})
    return _say(_open(script), script, "continuity, then pressure", result).state


def _view(state: PracticeState) -> dict[str, object]:
    return practice_view(
        state=state,
        rev=1,
        stage=COACHED,
        started_stage=COACHED,
        opened=True,
        finished=False,
        pending=None,
        in_flight=False,
    )


def test_open_has_no_step_in_play_and_the_judge_reads_every_message() -> None:
    script = build.fluid_numeric()

    result = build.opened(script, stage=COACHED)

    assert (result.kind, result.stage, result.entered_step) == ("open", COACHED, None)
    assert result.state.current is None
    readings = read_message(result.state, script, "4 m/s")
    assert needs_judge(result.state, script, COACHED, readings)
    assert sorted(readings.by_step) == [0, 1]


def test_flat_check_numbers_run_over_the_unmet_checks_of_undone_steps() -> None:
    script = build.fluid()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0, reasons=[0])).state

    assert [(c.step, c.check_index) for c in open_checks(state, script)] == [(1, 0), (2, 0)]


def test_plan_that_reaches_is_accepted_and_one_that_fails_names_only_the_students_words() -> None:
    script = build.fluid_numeric()
    message = "I will just add the areas together"
    raw = _judged().model_copy(
        update={"plan_verdict": "fails", "plan_failing_quote": "add the areas together"}
    )

    failed = _say(_open(script), script, message, verify_quotes(raw, message))
    invented = verify_quotes(
        raw.model_copy(update={"plan_failing_quote": "use Bernoulli"}), message
    )

    assert (failed.kind, failed.plan, failed.miss) == ("plan", "fails", False)
    assert failed.plan_failing_quote == "add the areas together"
    assert failed.state.plan.stated and not failed.state.plan.accepted
    assert failed.verdicts == () and failed.asks == () and failed.hint_given is None
    assert invented.plan_failing_quote is None
    assert _planned(script).plan.accepted


def test_accepted_plan_without_a_verbatim_quote_is_unclear() -> None:
    script = build.fluid_numeric()
    message = "I do not know how to start"
    raw = JudgeResult(
        kind="answer",
        plan_verdict="reaches",
        plan_quote="use continuity",
        reasons=[StepReason(step=0, quote="mass is kept")],
    )

    checked = verify_quotes(raw, message)
    result = _say(_open(script), script, message, checked)

    assert checked.plan_verdict == "unclear" and checked.reasons == []
    assert verify_quotes(raw.model_copy(update={"plan_quote": None}), message).plan_verdict == (
        "unclear"
    )
    assert (result.kind, result.plan) == ("plan", "unclear")
    assert not result.state.plan.stated and not result.state.steps[0].reason_ok
    assert _view(result.state)["awaiting"] == "plan"


def test_student_may_restate_or_start_working_after_a_failed_plan() -> None:
    script = build.fluid_numeric()
    fails = _judged().model_copy(update={"plan_verdict": "fails"})
    reaches = _judged().model_copy(update={"plan_verdict": "reaches", "plan_quote": "x"})
    state = _say(_open(script), script, "add the areas", fails).state

    restated = _say(state, script, "use continuity, then pressure", reaches)
    working = _say(state, script, "v2 = 4 m/s", _judged(matched=0, right=[(0, "4", "m/s")]))

    assert restated.kind == "plan" and restated.state.plan.accepted
    assert working.state.steps[0].met == [0] and working.asks == (Ask("reason", 0),)
    assert _view(working.state)["awaiting"] == "answer"


def test_a_result_before_any_plan_starts_the_attempt() -> None:
    script = build.fluid_numeric()

    said = _judged(matched=0, reasons=[0], right=[(0, "4", "m/s")])

    result = _say(_open(script), script, "v2 = 4 m/s", said)

    assert result.state.plan.stated and result.closed_steps == (0,)


def test_steps_close_in_the_students_own_order() -> None:
    script = build.fluid()

    level = _say(_planned(script), script, "the pipe is level", _judged(matched=1, met=[1]))
    said = _judged(matched=0, reasons=[0], right=[(0, "4", "m/s")])
    speed = _say(level.state, script, "4 m/s as mass is kept", said)

    assert level.closed_steps == (1,) and speed.closed_steps == (0,)
    assert speed.state.done_steps == [1, 0] and speed.state.current is None
    assert [s.outcome for s in speed.state.steps] == ["own", "own", None]


def test_one_message_can_close_two_steps() -> None:
    script = build.fluid()

    result = _say(
        _planned(script),
        script,
        "4 m/s, and the pipe is level",
        _judged(matched=0, met=[1], reasons=[0], right=[(0, "4", "m/s")]),
    )

    assert result.closed_steps == (0, 1) and not result.completes


def test_a_restated_given_closes_nothing() -> None:
    script = build.fluid_numeric()

    result = _say(_planned(script), script, "4 m/s", _judged(reasons=[0]))

    assert result.closed_steps == () and result.state.steps[0].met == []
    assert result.state.steps[0].reported == {} and result.verdicts == ()
    assert (result.miss, result.asks) == (False, (Ask("which_step", 0),))


@pytest.mark.parametrize(
    ("message", "matched", "check"),
    [
        ("4 m/s", 1, 1),  # the speed, an earlier step, filed under the pressure
        ("4 m/s", 1, None),
        ("194000 Pa", 0, 0),  # the pressure, a later step, filed under the speed
        ("194000 Pa", 0, None),
        ("4 m/s", 0, 1),  # right matched step, wrong stated check
    ],
)
def test_right_value_tied_to_the_wrong_step_is_never_a_miss(
    message: str, matched: int, check: int | None
) -> None:
    script = build.fluid_numeric()
    number, unit = message.split()
    stated = [] if check is None else [(check, number, unit)]

    result = _say(_planned(script), script, message, _judged(matched=matched, stated=stated))

    assert not result.miss and result.say_mistake is None
    assert all(step.misses == 0 for step in result.state.steps)
    assert not any(v.outcome in ("wrong", "wrong_unit") for v in result.verdicts)
    assert not any(c.cell == "charge" for c in result.cells)


def test_a_number_that_answers_another_step_is_asked_which_step() -> None:
    script = build.fluid_numeric()

    result = _say(_planned(script), script, "4 m/s", _judged(matched=1, stated=[(1, "4", "m/s")]))

    assert result.asks == (Ask("which_step", 0),) and result.step is None


def test_a_number_already_accepted_is_not_charged_against_another_step() -> None:
    script = build.fluid_numeric()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0, reasons=[0])).state

    result = _say(state, script, "4 m/s", _judged(matched=1, stated=[(0, "4", "m/s")]))

    assert not result.miss and result.state.steps[1].misses == 0


def test_a_wrong_number_the_judge_did_not_transcribe_is_asked_again() -> None:
    script = build.fluid_numeric()
    state = _planned(script)

    silent = _say(state, script, "5 m/s", _judged(matched=0))
    charged = _say(state, script, "5 m/s", _judged(matched=0, stated=[(0, "5", "m/s")]))

    assert (silent.miss, silent.asks, silent.say_mistake) == (False, (Ask("confirm", 0),), None)
    assert [v.outcome for v in silent.verdicts] == ["ask_again"]
    assert silent.state.steps[0].reported == {}
    assert charged.miss and (charged.step, charged.say_mistake) == (0, 0)
    assert [v.outcome for v in charged.verdicts] == ["wrong"]
    assert [c.cell for c in charged.cells] == ["charge"]
    assert charged.state.steps[0].reported["v2"].value == "5"


def test_two_misses_never_show_the_step() -> None:
    script = build.fluid_numeric()
    wrong = _judged(matched=0, stated=[(0, "5", "m/s")])

    first = _say(_planned(script), script, "5 m/s", wrong)
    second = _say(first.state, script, "5 m/s", wrong)
    third = _say(second.state, script, "5 m/s", wrong)

    assert [t.miss for t in (first, second, third)] == [True, True, True]
    assert [t.say_mistake for t in (first, second, third)] == [0, None, None]
    assert (first.offer, second.offer, third.offer) == (None, "hint", "hint")
    assert third.state.steps[0].outcome is None and third.closed_steps == ()


def test_giving_up_is_charged_to_the_first_undone_step_and_offers_help() -> None:
    script = build.fluid_numeric()

    result = _say(_planned(script), script, "no idea", _judged("give_up"))

    assert result.miss and (result.step, result.say_mistake, result.offer) == (0, 0, "hint")
    assert result.asks == ()


def test_an_unmet_idea_is_a_miss_on_the_matched_step_only() -> None:
    script = build.fluid()
    state = _planned(script)

    matched = _say(state, script, "it is warm", _judged(matched=1, unmet=[1]))
    unmatched = _say(state, script, "it is warm", _judged(unmet=[1]))

    assert matched.miss and matched.state.steps[1].misses == 1
    assert not unmatched.miss


@pytest.mark.parametrize(
    ("kind", "expected", "offer"),
    [
        ("off_topic", "decline", None),
        ("question", "question", None),
        ("hint_request", "hint_offer", "hint"),
    ],
)
def test_a_message_that_answers_nothing_changes_only_the_turn_count(
    kind: JudgeKind, expected: str, offer: str | None
) -> None:
    script = build.fluid_numeric()
    state = _planned(script)

    result = _say(state, script, "hm?", _judged(kind, matched=0))

    assert (result.kind, result.offer, result.miss) == (expected, offer, False)
    assert result.state == state.model_copy(update={"turns": state.turns + 1})


def test_giving_up_on_the_plan_is_no_miss_and_offers_a_hint() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, "no idea", _judged("give_up"))

    assert (result.kind, result.offer, result.miss) == ("hint_offer", "hint", False)


def test_a_message_about_a_done_step_is_a_question() -> None:
    script = build.fluid_numeric()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0, reasons=[0])).state

    result = _say(state, script, "why was that 9?", _judged(matched=0))

    assert (result.kind, result.miss) == ("question", False)


def test_route_code_cannot_check_is_no_miss() -> None:
    script = build.fluid_numeric()
    state = _planned(script)

    other = _say(state, script, "the momentum flux is 37", _judged(verifiable=False))
    unplaced = _say(state, script, "I got 37", _judged())

    assert (other.kind, other.miss, other.asks) == ("unverifiable", False, ())
    assert (unplaced.miss, unplaced.asks) == (False, (Ask("which_step", 0),))


def test_bare_final_answer_is_asked_why() -> None:
    script = build.fluid_numeric()

    result = _say(_open(script), script, "194000 Pa")

    assert (result.kind, result.completes, result.step) == ("ask", False, 1)
    assert result.asks == (Ask("reason", 0),)
    assert result.state.steps[1].needs_reason and result.closed_steps == ()


def test_final_answer_with_a_reason_completes_and_closes_the_rest_as_own_route() -> None:
    script = build.fluid_numeric()
    state = _say(_open(script), script, "194000 Pa").state

    result = _say(state, script, "because the speed rises", _judged(reasons=[1]))

    assert result.completes and result.closed_steps == (1, 0)
    assert [(s.outcome, s.own_route) for s in result.state.steps] == [
        ("own", True),
        ("own", False),
    ]
    assert result.state.summary.hinted_or_retried == 0


def test_a_weak_final_answer_needs_a_tie() -> None:
    script = build.fluid_numeric()
    speed, pressure = script.steps
    check = pressure.checks[0]
    assert isinstance(check, StoredNumericCheck)
    weak = pressure.model_copy(update={"checks": [check.model_copy(update={"leak_check": "weak"})]})
    script = script.model_copy(update={"steps": [speed, weak]})
    state = _planned(script)

    untied = _say(state, script, "194000 Pa", _judged(reasons=[1]))
    tied = _say(state, script, "194000 Pa", _judged(matched=1, reasons=[1]))

    assert untied.state.steps[1].met == [] and not untied.completes
    assert tied.completes


def test_three_hints_then_guided_is_offered() -> None:
    script = build.fluid()
    state = _planned(script)
    hints = []
    for _ in range(2):
        hints.append(_act(state, script, "hint"))
        state = hints[-1].state
    state = _say(state, script, "4 m/s", _judged(matched=0, reasons=[0])).state

    third = _act(state, script, "hint")
    fourth = _act(third.state, script, "hint")

    assert [t.offer for t in (*hints, third)] == [None, None, "more_help"]
    assert (third.kind, third.hint_step) == ("hint", 1)
    assert (fourth.kind, fourth.hint_given, fourth.offer) == ("hint_offer", None, "more_help")
    assert fourth.state.hints_used == 3 == sum(s.hints for s in fourth.state.steps)


def test_second_hint_on_a_step_names_its_formula() -> None:
    script = build.fluid_numeric()
    state = _planned(script)
    assert _view(state)["next_hint"] == "step"

    first = _act(state, script, "hint")
    second = _act(first.state, script, "hint")
    both = _act(second.state, script, "hint")

    assert (first.hint_given, first.hint_step) == ("step", 0)
    assert first.state.steps[0].nudged and not first.state.steps[0].formula_revealed
    assert _view(first.state)["next_hint"] == "formula"
    assert (second.hint_given, second.state.steps[0].formula_revealed) == ("formula", True)
    assert (both.kind, both.offer, both.state.hints_used) == ("hint_offer", "more_help", 2)
    assert _view(both.state)["can_ask_hint"] is False


def test_a_step_that_owes_its_reason_gets_no_hint() -> None:
    script = build.fluid_numeric()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0)).state

    result = _act(state, script, "hint")

    assert result.hint_step == 1


def test_problem_without_equations_completes_on_its_last_idea() -> None:
    script = build.conceptual()
    state = _planned(script)

    for position in range(len(script.steps)):
        number = [c.step for c in open_checks(state, script)].index(position)
        result = _say(state, script, "my idea", _judged(matched=position, met=[number]))
        state = result.state

        assert result.closed_steps == (position,)
        assert result.completes == (position == len(script.steps) - 1)


def test_coached_view_shows_only_done_steps() -> None:
    script = build.fluid()
    state = _planned(script)
    assert _view(state)["steps"] == []

    state = _say(state, script, "level pipe", _judged(matched=1, met=[1])).state
    state = _say(state, script, "4 m/s", _judged(matched=0, reasons=[0])).state
    view = _view(state)

    assert view["steps"] == [
        {"index": 1, "name": state.step_names[1], "status": "own", "misses": 0},
        {"index": 2, "name": state.step_names[0], "status": "own", "misses": 0},
    ]
    assert view["hints"] == {"used": 0, "limit": 3}
    assert (view["next_hint"], view["can_drop_down"]) == ("step", True)


def test_drop_to_guided_starts_at_the_first_undone_step() -> None:
    script = build.fluid()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0, reasons=[0])).state
    state = _say(state, script, "warm", _judged(matched=1, unmet=[0])).state

    result = _act(state, script, "more_help")

    assert (result.stage, result.entered_step, result.state.current) == (GUIDED, 1, 1)
    assert (result.state.steps[1].misses, result.state.steps[1].retried) == (0, True)


def test_a_question_holding_a_wrong_number_is_no_miss() -> None:
    script = build.fluid_numeric()
    asked = _judged("question", matched=1, stated=[(1, "5", "Pa")], right=[(0, "4", "m/s")])

    result = _say(_planned(script), script, "v2 = 4 m/s, so is P2 = 5 Pa?", asked)

    assert result.state.steps[0].met == [0]
    assert not result.miss and result.state.steps[1].misses == 0
    assert result.say_mistake is None and result.offer is None


def test_a_hinted_step_stays_after_a_hint_when_the_final_answer_closes_it() -> None:
    script = build.fluid_numeric()
    state = _act(_planned(script), script, "hint").state

    said = _judged(reasons=[1], right=[(1, "194000", "Pa")])

    result = _say(state, script, "194000 Pa, the speed rises", said)

    assert result.completes
    speed = result.state.steps[0]
    assert (speed.outcome, speed.own_route) == ("hint", False)


def test_a_question_reports_only_what_counted() -> None:
    script = build.ibp()
    asked = _judged("question", matched=1, met=[0])

    result = _say(_planned(script), script, "x^2 for v?", asked)

    assert result.closed_steps == (0,) and not result.miss
    assert not any(v.outcome == "wrong" for v in result.verdicts)


@pytest.mark.parametrize("said", ["same", "unclear"])
def test_a_number_the_judge_does_not_call_different_is_never_a_miss(said: Said) -> None:
    script = build.fluid_numeric()
    result = _judged(matched=0).model_copy(
        update={"stated": [StatedValue(check=0, number="5", quote="5", verdict=said)]}
    )

    played = _say(_planned(script), script, "it is 5 m/s", result)

    assert not played.miss and played.state.steps[0].met == []
    assert played.asks == (Ask("confirm", 0),)


def test_coached_never_shows_a_step_for_repeated_re_asks() -> None:
    script = build.fluid_numeric()
    state = _planned(script)

    for _ in range(MAX_REASKS + 2):
        result = _say(state, script, "it is 5 m/s", _judged(matched=0))
        state = result.state

    assert state.steps[0].outcome is None and result.closed_steps == ()


def test_coached_asks_and_verdicts_name_nothing_the_message_did_not_touch() -> None:
    """Rule 6: the next step is never given without a hint."""
    script = build.fluid_combined()
    message = "i started on the problem"

    result = _say(_planned(script), script, message, _judged(matched=0))
    payload = tutor.build_writer_payload(result, turn_context(script, message=message))
    fallback = tutor.fallback_reply(result, turn_context(script, message=message))

    assert (result.kind, result.miss) == ("ask", False)
    assert payload["asks"] == [{"ask_for": "value"}] and payload["verdicts"] == []
    assert fallback == "Send the value you got."


def test_coached_asks_only_about_the_check_the_message_tied_to() -> None:
    script = build.fluid_combined()
    idea = _judged(matched=0).model_copy(
        update={"idea": [IdeaJudgement(check=2, verdict="partly", evidence_quote="x")]}
    )

    result = _say(_planned(script), script, "the pipe is flat", idea)

    assert result.asks == (Ask("more", 2),)
    assert [v.check for v in result.verdicts] == [2]


@pytest.mark.parametrize("quoted", [False, True])
@pytest.mark.parametrize("matched", [0, 1, 2, 3])
def test_an_idea_item_on_a_symbolic_check_touches_nothing(matched: int, quoted: bool) -> None:
    """Rule 6: the judge answers for every symbolic check, on any message."""
    script = build.ibp()
    message = "i started on the problem"
    items = [
        IdeaJudgement(check=k, verdict="wrong", evidence_quote=message if quoted else "")
        for k in range(4)
    ]
    judged = verify_quotes(_judged(matched=matched).model_copy(update={"idea": items}), message)

    result = _say(_planned(script), script, message, judged)
    payload = tutor.build_writer_payload(result, turn_context(script, message=message))
    fallback = tutor.fallback_reply(result, turn_context(script, message=message))

    said = [item.get("about") for item in (*payload["asks"], *payload["verdicts"])]
    assert set(said) <= {None, "explanation"}
    assert not re.search(r"(?<![A-Za-z])[vF](?![A-Za-z])", fallback)
    if matched in (1, 3):  # its symbolic step: still asked for plain form, about nothing
        assert result.asks == (Ask("plain_form", None),)
        assert payload["asks"] == [{"ask_for": "plain_form"}]
        assert fallback == "Write your expression in plain form, for example x^2 + 3*x."


@pytest.mark.parametrize("message", ["i got 2 sections", "it weighs 5 kg"])
def test_a_number_in_no_checks_unit_ties_to_none_of_them(message: str) -> None:
    script = build.fluid_combined()

    result = _say(_planned(script), script, message, _judged(matched=0))
    fallback = tutor.fallback_reply(result, turn_context(script, message=message))

    assert not result.miss and all(ask.check is None for ask in result.asks)
    assert "m/s" not in fallback and "Pa" not in fallback


_REASONED_PLAN = "mass is kept so I use continuity, and the flow is steady so I use Bernoulli"


def _reasoned_plan(script: StoredScript, *, ideas: Sequence[int] = ()) -> Transition:
    """An accepted plan that the judge reads as saying why for every step."""
    judged = _judged().model_copy(
        update={
            "plan_verdict": "reaches",
            "plan_quote": "I use continuity",
            "reasons": [StepReason(step=n, quote="mass is kept") for n in range(len(script.steps))],
            "idea": [
                IdeaJudgement(check=k, verdict="right", evidence_quote="the flow is steady")
                for k in ideas
            ],
        }
    )
    return _say(_open(script), script, _REASONED_PLAN, verify_quotes(judged, _REASONED_PLAN))


def test_coached_never_completes_on_a_bare_final_number_after_a_reasoned_plan() -> None:
    """A reason attached to a step by the plan sentence, then only the final number."""
    script = build.fluid_numeric()
    plan = "mass is kept so I use continuity, and the flow is steady so I use Bernoulli"
    judged = _judged().model_copy(
        update={
            "plan_verdict": "reaches",
            "plan_quote": "I use continuity",
            "reasons": [
                StepReason(step=0, quote="mass is kept"),
                StepReason(step=1, quote="the flow is steady"),
            ],
        }
    )
    planned = _say(_open(script), script, plan, verify_quotes(judged, plan))

    result = _say(
        planned.state,
        script,
        "194000 Pa",
        _judged(matched=1, right=[(1, "194000", "Pa")]),
    )

    assert not result.completes


def test_reasons_given_in_the_plan_are_asked_for_again_as_each_step_is_worked() -> None:
    script = build.fluid_numeric()
    planned = _reasoned_plan(script)
    assert (planned.kind, planned.plan, planned.state.plan.accepted) == ("plan", "reaches", True)

    speed = _say(planned.state, script, "4 m/s", _judged(matched=0, right=[(0, "4", "m/s")]))
    speed_why = _say(speed.state, script, "because mass is kept", _judged(reasons=[0]))
    said = _judged(matched=1, right=[(0, "194000", "Pa")])
    pressure = _say(speed_why.state, script, "194000 Pa", said)

    assert (speed.asks, speed.closed_steps, speed.miss) == ((Ask("reason", 0),), (), False)
    assert speed_why.closed_steps == (0,)
    assert (pressure.asks, pressure.completes, pressure.miss) == ((Ask("reason", 0),), False, False)
    assert all(step.misses == 0 for step in pressure.state.steps)


def test_reasons_restated_with_the_worked_steps_complete_after_a_reasoned_plan() -> None:
    script = build.fluid_numeric()
    state = _reasoned_plan(script).state

    said = _judged(matched=0, reasons=[0], right=[(0, "4", "m/s")])
    speed = _say(state, script, "v2 = 4 m/s as mass is kept", said)
    said = _judged(matched=1, reasons=[1], right=[(0, "194000", "Pa")])
    pressure = _say(speed.state, script, "194000 Pa as the flow is steady", said)

    assert speed.closed_steps == (0,) and pressure.completes


def test_a_reason_in_a_message_that_works_no_step_does_not_count() -> None:
    script = build.fluid_numeric()
    state = _reasoned_plan(script).state

    talk = _say(state, script, "because mass is kept", _judged(reasons=[0, 1]))

    assert not any(step.reason_ok for step in talk.state.steps)


def test_drop_to_guided_keeps_no_reason_from_the_plan() -> None:
    """The plan sentence explains no step, not even one with an idea check."""
    script = build.fluid()

    planned = _reasoned_plan(script, ideas=[1])
    state = _say(planned.state, script, "4 m/s", _judged(matched=0, right=[(0, "4", "m/s")])).state
    dropped = _act(state, script, "more_help")

    assert planned.kind == "plan" and planned.state.steps[1].met == []
    assert not any(step.reason_ok for step in dropped.state.steps)
    assert (dropped.stage, dropped.entered_step, dropped.closed_steps) == (GUIDED, 0, ())


def test_an_untied_number_is_asked_to_be_confirmed_naming_nothing() -> None:
    script = build.fluid_combined()

    result = _say(_planned(script), script, "i got 4", _judged(matched=0))

    assert result.asks == (Ask("confirm", None),)


def test_an_unread_explanation_is_asked_for_naming_nothing() -> None:
    script = build.conceptual()

    result = _say(_planned(script), script, "i started on the problem", _judged(matched=0))

    assert result.asks == (Ask("explanation", None),)


def test_writing_a_symbol_ties_the_message_to_its_check() -> None:
    script = build.fluid_combined()

    result = _say(_planned(script), script, "v2 = 4", _judged(matched=0))

    assert [ask.check for ask in result.asks] == [0]
    assert [v.check for v in result.verdicts] == [0]


def test_an_expression_code_can_read_ties_the_message_to_its_check() -> None:
    script = build.ibp()

    result = _say(_planned(script), script, "x^3", _judged(matched=1))

    assert [(v.check, v.outcome) for v in result.verdicts] == [(0, "wrong")]


def _stating(number: str, quote: str, message: str) -> JudgeResult:
    """A transcription of check 0 the judge cannot compare, with its quote checked."""
    item = StatedValue(check=0, number=number, quote=quote, verdict="unclear")
    return verify_quotes(_judged(matched=0).model_copy(update={"stated": [item]}), message)


def test_a_transcription_the_message_does_not_hold_touches_nothing() -> None:
    """Rule 6: an invented value must not make Hoot name the check."""
    script = build.fluid_combined()
    message = "i started on the problem"

    result = _say(_planned(script), script, message, _stating("4", "4", message))

    assert result.asks == (Ask("confirm", None),) and result.verdicts == ()


def test_a_transcribed_value_ties_the_message_to_its_check() -> None:
    script = build.fluid_combined()

    result = _say(_planned(script), script, "i got 4", _stating("4", "4", "i got 4"))

    assert [ask.check for ask in result.asks] == [0]


def test_a_charged_value_is_not_then_asked_for() -> None:
    script = build.fluid_combined()
    wrong = _judged(matched=0, stated=[(0, "7", "")])

    result = _say(_planned(script), script, "7", wrong)

    assert result.miss and result.asks == ()


@pytest.mark.parametrize("asked", ["pressed", "typed"])
def test_a_hint_when_only_reasons_are_owed_says_so_and_charges_nothing(asked: str) -> None:
    script = build.fluid_numeric()
    state = _say(_planned(script), script, "4 m/s", _judged(matched=0)).state
    said = _judged(matched=1, right=[(0, "194000", "Pa")])
    state = _say(state, script, "194000 Pa", said).state
    assert all(step.needs_reason for step in state.steps)

    if asked == "pressed":
        result = _act(state, script, "hint")
    else:
        result = _say(state, script, "hint please", _judged("hint_request"))
    reply = tutor.fallback_reply(result, turn_context(script))

    assert result.kind == "hint_offer"
    assert reply == (
        "Your results are accepted. Only the reasons are missing: "
        "say why the relations and numbers you used apply."
    )
    assert (result.state.hints_used, result.state.steps) == (state.hints_used, state.steps)


def _send(
    state: PracticeState, script: StoredScript, message: str, result: JudgeResult
) -> Transition:
    """One turn with exactly what the judge sent, quote-checked: no transcription is
    added for it, as ``_say`` does."""
    readings = read_message(state, script, message)
    return decide(state, script, COACHED, "answer", readings, verify_quotes(result, message))


def _why(
    *reasons: tuple[int, str], plan: PlanVerdict | None = None, quote: str = ""
) -> JudgeResult:
    return JudgeResult(
        kind="answer",
        plan_verdict=plan,
        plan_quote=quote or None,
        reasons=[StepReason(step=step, quote=said) for step, said in reasons],
    )


def _value(step: int, check: int, number: str, unit: str) -> JudgeResult:
    said = f"{number} {unit}"
    stated = StatedValue(check=check, number=number, unit=unit, quote=said, verdict="same")
    return JudgeResult(kind="answer", matched_step=step, stated=[stated])


_GIVENS = (
    "I use continuity with v1 = 2 m/s because mass is kept, "
    "then Bernoulli with P1 = 200000 Pa because the flow is steady"
)
_GIVENS_WHY = ((0, "mass is kept"), (1, "the flow is steady"))
_FORMULAS = (
    "Find v2 = A1 v1 / A2 because mass is kept, "
    "then P2 = P1 + rho/2 (v1^2 - v2^2) because the flow is steady"
)
_ACCEPTED = ("continuity, then pressure", _why(plan="reaches", quote="continuity"))
_RESENT = (_GIVENS, _why(*_GIVENS_WHY))
_UNCLEAR = (_GIVENS, _why(*_GIVENS_WHY, plan="unclear"))
_UNQUOTED = (_GIVENS, _why(*_GIVENS_WHY, plan="reaches", quote="use Bernoulli first"))
_WRITTEN = (_FORMULAS, _why(*_GIVENS_WHY, plan="unclear"))


@pytest.mark.parametrize(
    "turns",
    [
        [_ACCEPTED, _RESENT],
        [
            _ACCEPTED,
            (
                "the pressure starts at 200000 Pa and the flow is steady",
                _why((1, "the flow is steady")),
            ),
        ],
        [_UNCLEAR],
        [_UNQUOTED],
        [_UNCLEAR, _ACCEPTED],
        [_WRITTEN],
        [_WRITTEN, _ACCEPTED],
    ],
    ids=[
        "plan resent with givens",
        "given restated with a reason",
        "first plan unclear",
        "reaches without a verbatim quote",
        "unclear then accepted",
        "unclear with formulas",
        "formulas then accepted",
    ],
)
def test_a_reason_beside_givens_or_in_an_unsettled_plan_is_asked_for_again(
    turns: list[tuple[str, JudgeResult]],
) -> None:
    script = build.fluid_numeric()
    state = _open(script)
    for message, result in turns:
        state = _send(state, script, message, result).state

    final = _send(state, script, "194000 Pa", _value(1, 1, "194000", "Pa"))

    assert not final.completes and not final.miss
    assert final.asks == (Ask("reason", 0),)


def test_resent_givens_do_not_let_a_final_number_skip_an_untouched_idea_step() -> None:
    script = build.fluid()
    state = _send(_open(script), script, *_ACCEPTED).state
    said = _why((0, "mass is kept"), (1, "then Bernoulli"), (2, "the flow is steady"))
    state = _send(state, script, _GIVENS, said).state

    final = _send(state, script, "194000 Pa", _value(2, 2, "194000", "Pa"))

    assert not final.completes and final.closed_steps == ()
    assert final.asks == (Ask("reason", 0),)


@pytest.mark.parametrize(
    ("script", "step", "given", "why", "number", "unit"),
    [
        (
            build.fluid_numeric(),
            0,
            "it enters at 2 m/s and mass is kept",
            "mass is kept",
            "4",
            "m/s",
        ),
        (
            build.macro(),
            1,
            "from 2859.5 to 13598.5 billion dollars, I subtract because both are already real",
            "because both are already real",
            "10739",
            "billion dollars",
        ),
    ],
    ids=["speed", "change"],
)
def test_a_given_restated_with_a_reason_does_not_close_the_step(
    script: StoredScript, step: int, given: str, why: str, number: str, unit: str
) -> None:
    state = _send(_open(script), script, *_ACCEPTED).state
    state = _send(state, script, given, _why((step, why))).state

    result = _send(state, script, f"{number} {unit}", _value(step, step, number, unit))

    assert result.closed_steps == () and not result.miss
    assert result.asks == (Ask("reason", 0),)


@pytest.mark.parametrize("turns", [[_ACCEPTED, _RESENT], [_UNCLEAR]], ids=["resent", "unclear"])
def test_drop_to_guided_carries_no_reason_from_restated_givens(
    turns: list[tuple[str, JudgeResult]],
) -> None:
    script = build.fluid_numeric()
    state = _open(script)
    for message, result in turns:
        state = _send(state, script, message, result).state

    dropped = _act(state, script, "more_help")

    assert dropped.stage == GUIDED
    assert not any(step.reason_ok for step in dropped.state.steps)


def test_a_plan_message_that_also_holds_a_value_gives_no_reason() -> None:
    script = build.fluid_numeric()
    message = "by continuity v2 = 4 m/s because mass is kept"
    said = _value(0, 0, "4", "m/s").model_copy(
        update={
            "plan_verdict": "reaches",
            "plan_quote": "by continuity",
            "reasons": [StepReason(step=0, quote="mass is kept")],
        }
    )

    result = _send(_open(script), script, message, said)

    assert result.state.steps[0].met == [0] and not result.state.steps[0].reason_ok
    assert result.closed_steps == () and result.asks == (Ask("reason", 0),)


def test_reasons_for_both_steps_given_at_the_end_complete_with_nothing_charged() -> None:
    script = build.fluid_numeric()
    state = _send(_open(script), script, *_ACCEPTED).state
    state = _send(state, script, "4 m/s", _value(0, 0, "4", "m/s")).state
    state = _send(state, script, "194000 Pa", _value(1, 1, "194000", "Pa")).state

    message = "mass is kept and the flow is steady"
    result = _send(state, script, message, _why(*_GIVENS_WHY))

    assert result.completes and result.state.hints_used == 0
    assert all(step.misses == 0 for step in result.state.steps)


def _speed_as(
    state: PracticeState,
    script: StoredScript,
    kind: JudgeKind,
    frame: str,
    number: str,
    said: str,
    *others: StatedValue,
) -> tuple[list[list[int]], str, bool, list[int]]:
    """A turn matched to the pressure step, with the speed written ``said`` in ``frame``
    and agreed by the judge: (checks met, kind, miss, misses), each per step."""
    speed = StatedValue(
        check=0, number=number, unit="m/s", quote=f"v2 is {said} m/s", verdict="same"
    )
    judged = JudgeResult(kind=kind, matched_step=1, stated=[speed, *others])
    result = _send(state, script, frame.format(said), judged)
    steps = result.state.steps
    return [s.met for s in steps], result.kind, result.miss, [s.misses for s in steps]


@pytest.mark.parametrize(("number", "said"), [("3 2/2", "3 and 2/2"), ("8/2", "8/2")])
def test_a_value_accepted_on_the_judges_word_is_progress_before_a_plan(
    number: str, said: str
) -> None:
    """Owner's decision of 2026-12-24: it counts as a value code could already read
    does, so the turn is no free plan turn and the other step's wrong value costs a try."""
    script = build.fluid_numeric()
    pressure = StatedValue(
        check=1, number="206", unit="kPa", quote="P2 = 206 kPa", verdict="different"
    )
    frame = "v2 is {} m/s, so P2 = 206 kPa"

    plain = _speed_as(_open(script), script, "answer", frame, "4", "4", pressure)
    agreed = _speed_as(_open(script), script, "answer", frame, number, said, pressure)

    assert agreed == plain == ([[0], []], "feedback", True, [0, 1])


@pytest.mark.parametrize(("number", "said"), [("3 2/2", "3 and 2/2"), ("8/2", "8/2")])
def test_a_value_accepted_on_the_judges_word_is_progress_on_a_give_up_turn(
    number: str, said: str
) -> None:
    """Owner's decision of 2026-12-24: another step's newly accepted value is progress,
    so giving up is not charged, as with that value written as a plain number.

    The "8/2" row is the one that depends on progress: "3 and 2/2" leaves several
    numbers for the pressure check, and a give-up beside such a half-read ask is free
    whatever counts as progress."""
    script = build.fluid_numeric()
    state = _planned(script)
    frame = "v2 is {} m/s but I give up on the pressure"

    plain = _speed_as(state, script, "give_up", frame, "4", "4")
    agreed = _speed_as(state, script, "give_up", frame, number, said)

    assert agreed == plain == ([[0], []], "ask", False, [0, 0])


@pytest.mark.parametrize(
    ("message", "number"), [("v2 = 9 m/s as it narrows", "9"), ("v2 is 9/1 m/s", "9/1")]
)
@pytest.mark.parametrize("plan_verdict", ["unclear", "reaches", "fails"])
def test_wrong_work_before_a_plan_is_said_and_costs_nothing(
    message: str, number: str, plan_verdict: PlanVerdict
) -> None:
    """Owner decision, 2026-12-24: said to be wrong, still no try charged."""
    script = build.fluid_numeric()
    wrong = _judged(matched=0, stated=[(0, number, "m/s")]).model_copy(
        update={"plan_verdict": plan_verdict}
    )

    result = _say(_open(script), script, message, wrong)

    assert (result.kind, result.wrong_value, result.miss) == ("plan", True, False)
    assert [step.misses for step in result.state.steps] == [0, 0]
    assert result.state.steps[0].reported == {}
    assert result.state.plan.accepted == (plan_verdict == "reaches")


def test_giving_up_with_wrong_work_before_a_plan_is_told_so() -> None:
    script = build.fluid_numeric()
    wrong = _judged("give_up", matched=0, stated=[(0, "9", "m/s")])

    result = _say(_open(script), script, "9 m/s? I give up", wrong)

    assert (result.kind, result.wrong_value, result.miss) == ("hint_offer", True, False)


@pytest.mark.parametrize(
    ("kind", "matched", "number"),
    [
        ("question", 0, "9"),  # a question is never charged
        ("answer", None, "9"),  # no step to hold it against
        ("answer", 0, "4"),  # right by code, the judge disagrees
        ("answer", 1, "9"),  # not a number of that step
    ],
)
def test_work_that_would_cost_nothing_after_a_plan_is_not_called_wrong(
    kind: JudgeKind, matched: int | None, number: str
) -> None:
    script = build.fluid_numeric()
    stated = [(0, number, "m/s")] if matched != 1 else []

    result = _say(
        _open(script), script, f"{number} m/s", _judged(kind, matched=matched, stated=stated)
    )

    assert not result.wrong_value and not result.miss


def test_a_wrong_expression_before_a_plan_is_said_to_be_wrong() -> None:
    script = build.ibp()

    result = _say(_open(script), script, "x", _judged(matched=1))

    assert (result.kind, result.wrong_value, result.miss) == ("plan", True, False)
