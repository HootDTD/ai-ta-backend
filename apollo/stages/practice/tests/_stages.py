"""Guided and Coached turns for the tutor tests, made by the engine itself."""

from __future__ import annotations

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice.engine import (
    Action,
    JudgeKind,
    JudgeResult,
    StatedValue,
    StepReason,
    Transition,
    decide,
)
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tests import _builders
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.script_schema import StoredScript


def why(kind: JudgeKind = "answer") -> JudgeResult:
    """A judge result that found the student's reason at Guided."""
    return _builders.judge(kind).model_copy(update={"gave_reason": True, "reason_quote": "x"})


def coached_judge(
    kind: JudgeKind = "answer",
    *,
    matched: int | None = None,
    right: dict[int, str] | None = None,
    reasons: tuple[int, ...] = (),
    verifiable: bool = True,
) -> JudgeResult:
    """A verified Coached judge result; ``right`` is value by flat check number."""
    return JudgeResult(
        kind=kind,
        matched_step=matched,
        stated=[
            StatedValue(check=k, number=v, quote=v, verdict="same")
            for k, v in (right or {}).items()
        ],
        reasons=[StepReason(step=step, quote="x") for step in reasons],
        verifiable=verifiable,
    )


def plan(verdict: str, quote: str | None = None) -> JudgeResult:
    return JudgeResult.model_validate(
        {
            "kind": "answer",
            "plan_verdict": verdict,
            "plan_quote": "x",
            "plan_failing_quote": quote,
        }
    )


def act(state: PracticeState, script: StoredScript, stage: int, action: Action) -> Transition:
    return decide(state, script, stage, action, None, None)


def say(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    message: str,
    result: JudgeResult | None = None,
) -> Transition:
    return _builders.answer(state, script, Turn(message, result), stage=stage)


def turns(script: StoredScript, stage: int) -> list[Transition]:
    """One attempt through every kind of turn the stage has, the drop included."""
    opened = _builders.opened(script, stage=stage)
    made = [opened]
    if stage == GUIDED:
        hinted = act(opened.state, script, stage, "hint")
        again = act(hinted.state, script, stage, "hint")
        made += [hinted, again, act(again.state, script, stage, "hint")]
        messages: list[tuple[str, JudgeResult | None]] = [
            ("what is this?", _builders.judge("question")),
            ("tell me a joke", _builders.judge("off_topic")),
            ("I give up", _builders.judge("give_up")),
            ("I give up", _builders.judge("give_up")),
            ("4 m/s", None),
        ]
    else:
        messages = [
            ("I will guess", plan("fails", "guess")),
            ("continuity, then pressure", plan("reaches")),
            ("I give up", coached_judge("give_up")),
            ("what is this?", coached_judge("question")),
            ("I tried another way", coached_judge(verifiable=False)),
            ("v2 = 4 m/s", coached_judge(matched=0, right={0: "4"})),
        ]
        hinted = act(opened.state, script, stage, "hint")
        made += [hinted, act(hinted.state, script, stage, "hint")]
    state = opened.state
    for message, result in messages:
        if made[-1].completes or (stage == GUIDED and state.current is None):
            break
        made.append(say(state, script, stage, message, result))
        state = made[-1].state
        if not made[-1].completes:
            made.append(act(state, script, stage, "more_help"))
    if stage == COACHED and not made[-1].completes:
        made.append(act(state, script, stage, "hint"))
    return made
