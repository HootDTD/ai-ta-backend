"""Rules 5, 6 and 9 at Guided and Coached: what reaches the student."""

from __future__ import annotations

import time
from typing import Any, get_args

import pytest

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice import tutor
from apollo.stages.practice.engine import (
    Ask,
    AskWhat,
    JudgeResult,
    Transition,
    decide,
    read_message,
)
from apollo.stages.practice.leak_checks import check_draft
from apollo.stages.practice.tests import _builders, _stages
from apollo.stages.practice.tests._model import FakeModel, turn_context, written
from apollo.stages.practice.tests.test_tutor_payload import _SCRIPTS
from apollo.stages.script_schema import StoredScript

_CLEAN = {"gives_formula": False, "gives_next_step": False}


def _deadline() -> float:
    return time.monotonic() + 45.0


def _fake(monkeypatch: pytest.MonkeyPatch, *answers: object) -> FakeModel:
    fake = FakeModel(list(answers))  # type: ignore[arg-type]
    monkeypatch.setattr(tutor, "call_structured", fake)
    return fake


@pytest.mark.parametrize("stage", [GUIDED, COACHED])
@pytest.mark.parametrize(
    ("number", "verdict", "closed"), [("194", "same", True), ("206", "different", False)]
)
async def test_stated_value_closes_a_step_in_guided_and_coached(
    monkeypatch: pytest.MonkeyPatch, stage: int, number: str, verdict: str, closed: bool
) -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=stage)
    if stage == GUIDED:
        state = _stages.say(
            opened.state, script, stage, "4 m/s since mass is kept", _stages.why()
        ).state
    else:
        state = _stages.say(
            opened.state,
            script,
            stage,
            "v2 = 4 m/s",
            _stages.coached_judge(matched=0, right={0: "4"}, reasons=(0,)),
        ).state
    quote = f"{number} in kPa" if closed else f"{number} kPa"
    message = f"P2 is {quote} because Bernoulli trades speed for pressure"
    stated = [
        {
            "check": 0,
            "number": number,
            "unit": "kPa",
            "quote": quote,
            "verdict": verdict,
        }
    ]
    said: dict[str, Any] = {"kind": "answer", "stated": stated}
    if stage == GUIDED:
        said |= {"gave_reason": True, "reason_quote": "because Bernoulli", "named_formula": True}
    else:
        said |= {
            "matched_step": 1,
            "verifiable": True,
            "reasons": [{"step": 1, "quote": "because Bernoulli"}],
        }
    fake = _fake(monkeypatch, said)
    turn = turn_context(script, message=message, attempt_text=message)
    readings = read_message(state, script, message)

    judged, _ = await tutor.judge_message(turn, state, stage, readings, deadline=_deadline())
    result = decide(state, script, stage, "answer", readings, judged)

    assert (1 in result.closed_steps, result.miss) == (closed, not closed)
    assert fake.calls[0]["system"] == tutor._JUDGE_SYSTEMS[stage]


async def test_guided_reply_naming_the_formula_early_is_replaced(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=GUIDED)
    early = written(f"Use {script.steps[0].formula.name} here.")
    fake = _fake(monkeypatch, early, written("Which idea links the two ends?"), _CLEAN)

    reply = await tutor.write_reply(opened, turn_context(script), deadline=_deadline())

    assert (reply.content, reply.fallback) == ("Which idea links the two ends?", False)
    assert fake.calls[1]["payload"]["violation"] == ["formula"]
    assert [call["purpose"] for call in fake.calls] == [
        "tutor_writer",
        "tutor_writer",
        "leak_judge",
    ]
    assert fake.calls[0]["system"] == tutor._WRITER_SYSTEMS[GUIDED]
    assert reply.usage["calls"] == 3


@pytest.mark.parametrize("gives_twice", [False, True])
async def test_coached_reply_giving_the_next_step_is_replaced(
    monkeypatch: pytest.MonkeyPatch, gives_twice: bool
) -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=COACHED)
    planned = _stages.say(opened.state, script, COACHED, "my plan", _stages.plan("reaches"))
    gives = {**_CLEAN, "gives_next_step": True}
    second = gives if gives_twice else _CLEAN
    fake = _fake(monkeypatch, written("Now find the speed."), gives, written("Go on."), second)

    reply = await tutor.write_reply(
        planned,
        turn_context(script, message="my plan", attempt_text="my plan"),
        deadline=_deadline(),
    )

    assert fake.calls[2]["payload"]["violation"] == ["next_step"]
    assert reply.fallback is gives_twice
    assert (reply.content == "Go on.") is not gives_twice
    assert "Now find the speed." not in reply.content


async def test_a_method_named_in_the_plan_may_be_repeated_many_turns_later(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _builders.fluid_numeric()
    name = script.steps[0].formula.name
    opened = _builders.opened(script, stage=COACHED)
    planned = _stages.say(opened.state, script, COACHED, "my plan", _stages.plan("reaches"))
    later = [{"role": "student", "text": f"line {n}"} for n in range(20)]
    turn = turn_context(
        script, message="so?", history=later, attempt_text=f"I will use {name}\n" + "line\n" * 20
    )
    fake = _fake(monkeypatch, written(f"Your {name} plan still works."), _CLEAN)

    reply = await tutor.write_reply(planned, turn, deadline=_deadline())

    assert not reply.fallback and name in reply.content
    assert fake.calls[0]["payload"]["history"] == later[-8:]


@pytest.mark.parametrize("stage", [WALKTHROUGH, GUIDED, COACHED])
async def test_only_the_walkthrough_writer_is_asked_about_the_next_step(
    monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    """At Guided and Coached the model check judges that, so the writer's word is not asked for."""
    script = _builders.fluid_numeric()
    fake = _fake(monkeypatch, written("Go on."), _CLEAN)

    await tutor.write_reply(
        _builders.opened(script, stage=stage)
        if stage != COACHED
        else _stages.say(
            _builders.opened(script, stage=stage).state,
            script,
            stage,
            "my plan",
            _stages.plan("reaches"),
        ),
        turn_context(script, message="my plan", attempt_text="my plan"),
        deadline=_deadline(),
    )

    writer = fake.calls[0]
    asked = stage == WALKTHROUGH
    assert ("gives_next_step" in writer["schema"]["properties"]) is asked
    assert ("gives_next_step" in writer["system"]) is asked


def _fallback_turns(script: StoredScript, stage: int) -> list[Transition]:
    made = _stages.turns(script, stage)
    state = _builders.opened(script, stage=stage).state
    step = 0 if stage == COACHED else None
    for what in get_args(AskWhat):
        at = None if what == "which_step" else step
        made.append(Transition(state=state, stage=stage, kind="ask", asks=(Ask(what, 0),), step=at))
    made.append(Transition(state=state, stage=stage, kind="question"))
    made.append(Transition(state=state, stage=stage, kind="feedback"))
    return made


@pytest.mark.parametrize("make", _SCRIPTS)
@pytest.mark.parametrize("stage", [GUIDED, COACHED])
def test_fallback_passes_every_check_at_stages_two_and_three(make: object, stage: int) -> None:
    script: StoredScript = make()  # type: ignore[operator]
    message = "I give up"

    for transition in _fallback_turns(script, stage):
        turn = turn_context(script, message=message, attempt_text=message)
        content = tutor.fallback_reply(transition, turn)
        # Only what the writer may be sent exempts copied wording.
        writer_text = (
            tutor._writer_text(tutor.build_writer_payload(transition, turn))
            if transition.stage == WALKTHROUGH
            else ""
        )
        leaks = tutor._leak_context(
            turn,
            transition.state,
            transition.stage,
            writer_text=writer_text,
            hinted_step=transition.hint_step,
            shown_steps=transition.closed_steps,
        )

        assert content
        assert check_draft(content, [], leaks, transition.stage, ()) == []
        if transition.stage != WALKTHROUGH:
            for position, step in enumerate(script.steps):
                if position not in transition.state.done_steps:
                    assert step.instruction not in content


def test_fallback_of_a_drop_into_walkthrough_gives_the_instruction_and_formula() -> None:
    script = _builders.fluid_numeric()
    opened = _builders.opened(script, stage=GUIDED)
    dropped = _stages.act(opened.state, script, GUIDED, "more_help")

    content = tutor.fallback_reply(dropped, turn_context(script))

    assert script.steps[0].instruction in content
    assert f"Use: {script.steps[0].formula.name}" in content


@pytest.mark.parametrize(
    ("script", "given", "explains"),
    [
        (_builders.conceptual(), (), True),
        (_builders.fluid(), ("4 m/s",), True),
        (_builders.fluid_numeric(), (), False),
    ],
    ids=["ideas only", "explanation after a number", "numeric"],
)
def test_guided_fallback_asks_for_what_the_step_asks(
    script: StoredScript, given: tuple[str, ...], explains: bool
) -> None:
    transition = _builders.opened(script, stage=GUIDED)
    for message in given:
        transition = _stages.say(transition.state, script, GUIDED, message, _stages.why())

    content = tutor.fallback_reply(transition, turn_context(script))

    assert ("Explain this step in your own words, and say why." in content) is explains
    assert ("compute" in content) is not explains


def _first_value_without_a_plan(script: StoredScript) -> Transition:
    opened = _builders.opened(script, stage=COACHED)
    judged = _stages.coached_judge(matched=0, right={0: "4"})
    judged = judged.model_copy(update={"plan_verdict": "unclear"})
    return _stages.say(opened.state, script, COACHED, "4 m/s", judged)


def test_coached_right_first_answer_without_a_plan_is_told_what_is_owed() -> None:
    """The value started the attempt, so no reply asks for a plan."""
    script = _builders.fluid_numeric()
    transition = _first_value_without_a_plan(script)
    turn = turn_context(script, message="4 m/s", attempt_text="4 m/s")

    assert transition.state.plan.stated and transition.plan is None
    assert "plan" not in tutor.build_writer_payload(transition, turn)
    assert tutor.fallback_reply(transition, turn) == (
        "Your result for this step is accepted. Only the reason is missing: "
        "say why that relation and those numbers apply."
    )


def test_coached_value_for_part_of_a_step_without_a_plan_asks_for_no_plan() -> None:
    script = _builders.fluid_combined()
    transition = _first_value_without_a_plan(script)

    content = tutor.fallback_reply(transition, turn_context(script, message="4 m/s"))

    assert transition.state.steps[0].met == [0] and transition.plan is None
    assert "how you will get" not in content


def _hint_offer(stage: int, offer: str) -> Transition:
    state = _builders.opened(_builders.fluid_numeric(), stage=stage).state
    return Transition(state=state, stage=stage, kind="hint_offer", offer=offer)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("transition", "expected"),
    [
        (
            _builders.opened(_builders.fluid_numeric(), stage=COACHED),
            "How will you approach this problem? Tell me your plan before you start.",
        ),
        (
            Transition(
                state=_builders.opened(_builders.fluid_numeric(), stage=COACHED).state,
                stage=COACHED,
                kind="unverifiable",
            ),
            "I can't check this step on your route; I'll check your final answer",
        ),
        (_hint_offer(GUIDED, "hint"), "Use the hint button when you want a hint."),
        (
            _hint_offer(GUIDED, "more_help"),
            'I have no further hint to give here. "I need more help" moves you down to Walkthrough.',
        ),
        (
            _hint_offer(COACHED, "more_help"),
            'I have no further hint to give here. "I need more help" moves you down to Guided.',
        ),
    ],
)
async def test_fixed_replies_make_no_writer_call(
    monkeypatch: pytest.MonkeyPatch, transition: Transition, expected: str
) -> None:
    fake = _fake(monkeypatch)

    reply = await tutor.write_reply(
        transition, turn_context(_builders.fluid_numeric()), deadline=_deadline()
    )

    assert (reply.content, reply.fallback, reply.usage["calls"]) == (expected, False, 0)
    assert fake.calls == []


def _wrong_before_plan(script: StoredScript, verdict: str, kind: str = "answer") -> Transition:
    opened = _builders.opened(script, stage=COACHED)
    message = "v2 = 9 m/s"
    judged = JudgeResult.model_validate(
        {
            "kind": kind,
            "matched_step": 0,
            "plan_verdict": verdict,
            "stated": [
                {"check": 0, "number": "9", "unit": "m/s", "quote": message, "verdict": "different"}
            ],
        }
    )
    return _stages.say(opened.state, script, COACHED, message, judged)


def test_the_coached_writer_is_told_a_value_is_wrong_and_given_no_value() -> None:
    script = _builders.fluid_numeric()

    payload = tutor.build_writer_payload(
        _wrong_before_plan(script, "unclear"), turn_context(script, message="v2 = 9 m/s")
    )

    assert payload["wrong_value"] is True and payload["plan"] == "unclear"
    assert payload["verdicts"] == [] and "4" not in str(payload["history"])


@pytest.mark.parametrize("verdict", ["unclear", "fails", "reaches"])
def test_the_coached_fallback_says_the_value_is_wrong(verdict: str) -> None:
    script = _builders.fluid_numeric()

    reply = tutor.fallback_reply(
        _wrong_before_plan(script, verdict), turn_context(script, message="v2 = 9 m/s")
    )

    assert "not right" in reply and tutor._PLAN_LINES[verdict] in reply
    assert "4 m/s" not in reply and "not right" not in tutor._PLAN_LINES[verdict]


def test_the_code_worded_hint_offer_says_the_value_is_wrong_and_asks_for_the_plan() -> None:
    script = _builders.fluid_numeric()

    reply = tutor.fallback_reply(
        _wrong_before_plan(script, "unclear", "give_up"), turn_context(script)
    )

    assert "not right" in reply and "plan" in reply and "hint button" in reply


def _guided_named(script: StoredScript) -> Transition:
    """The first step, its formula named by the student and no hint spent."""
    opened = _builders.opened(script, stage=GUIDED)
    return _stages.say(
        opened.state, script, GUIDED, "is it continuity?", _builders.judge("question")
    )


def test_the_guided_writer_may_place_values_only_once_a_hint_is_spent() -> None:
    """Owner decision, 2026-12-24: which given goes into which term costs a hint."""
    script = _builders.fluid_numeric()
    named = _guided_named(script)
    hinted = _stages.act(named.state, script, GUIDED, "hint")
    turn = turn_context(script, message="is it continuity?")

    before = tutor.build_writer_payload(named, turn)["step"]
    after = tutor.build_writer_payload(hinted, turn)["step"]

    assert "may_place_values" not in before and after["may_place_values"] is True
    for step in (before, after):
        assert not {"inputs", "instruction", "formula"} & set(step)


def test_script_text_that_places_a_given_is_held_until_a_hint() -> None:
    script = _builders.fluid_numeric()
    steps = list(script.steps)
    steps[0] = steps[0].model_copy(update={"why": "Put v1 = 2 m/s into it."})
    script = script.model_copy(update={"steps": steps})
    opened = _builders.opened(script, stage=GUIDED)
    hinted = _stages.act(opened.state, script, GUIDED, "hint")

    assert "why" not in tutor.build_writer_payload(opened, turn_context(script))["step"]
    assert "why" in tutor.build_writer_payload(hinted, turn_context(script))["step"]


async def test_guided_draft_placing_a_given_before_a_hint_is_written_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _builders.fluid_numeric()
    named = _guided_named(script)
    fake = _fake(
        monkeypatch,
        written("Continuity fits. Set $v_1 = 2$ m/s on the left."),
        written("Continuity fits. Set it up."),
        _CLEAN,
    )

    reply = await tutor.write_reply(named, turn_context(script), deadline=_deadline())

    assert (reply.content, reply.fallback) == ("Continuity fits. Set it up.", False)
    assert fake.calls[1]["payload"]["violation"] == ["placement"]


@pytest.mark.parametrize("hinted", [False, True])
def test_a_mistake_that_places_a_given_reaches_the_student_only_after_a_hint(
    hinted: bool,
) -> None:
    """Neither the writer nor the code-written fallback places a given for free."""
    script = _builders.fluid_numeric()
    mistake = "Using v1 = 2 m/s with A2 = 0.005 m^2, which inverts the ratio."
    steps = list(script.steps)
    steps[0] = steps[0].model_copy(update={"usual_mistake": mistake})
    script = script.model_copy(update={"steps": steps})
    state = _guided_named(script).state
    if hinted:
        state = _stages.act(state, script, GUIDED, "hint").state
    message = "v2 = 1 m/s"
    judged = JudgeResult.model_validate(
        {
            "kind": "answer",
            "stated": [
                {"check": 0, "number": "1", "unit": "m/s", "quote": message, "verdict": "different"}
            ],
        }
    )
    missed = _stages.say(state, script, GUIDED, message, judged)
    turn = turn_context(script, message=message)

    payload = tutor.build_writer_payload(missed, turn)["step"]
    fallback = tutor.fallback_reply(missed, turn)

    assert missed.miss
    assert (payload.get("usual_mistake") == mistake) is hinted
    assert (mistake in fallback) is hinted
