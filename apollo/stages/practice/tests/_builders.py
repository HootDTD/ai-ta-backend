"""Stored scripts for packaged problems, and a player that runs messages through the engine.

Built with the authoring evaluator, so every expected value and tolerance is the
real one. Packaged subjects only.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

from apollo.stages.model import WALKTHROUGH
from apollo.stages.practice.engine import (
    IdeaJudgement,
    JudgeKind,
    JudgeResult,
    Readings,
    StatedValue,
    Transition,
    decide,
    needs_judge,
    read_message,
)
from apollo.stages.practice.state import PracticeState, new_state
from apollo.stages.script_eval import evaluate_script
from apollo.stages.script_schema import ProblemFacts, ScriptDraft, StoredScript, script_sha

_REPO = Path(__file__).resolve().parents[4]
_DRAFTS = _REPO / "apollo/stages/tests/fixtures/scripts"
_PROBLEMS = (
    "fluid_bernoulli_01",
    "calc_ibp_01",
    "macro_real_gdp_growth",
    "calc_limit_comparison_02",
)


def _load(name: str) -> tuple[dict[str, Any], ProblemFacts]:
    document = json.loads((_DRAFTS / f"{name}.json").read_text())
    payload = json.loads((_REPO / document["problem_file"]).read_text())
    return document["draft"], ProblemFacts.from_payload(payload)


def problem_payload(name: str) -> dict[str, Any]:
    """The packaged problem behind one of the drafts, as it is stored in the repo."""
    document = json.loads((_DRAFTS / f"{name}.json").read_text())
    payload: dict[str, Any] = json.loads((_REPO / document["problem_file"]).read_text())
    return payload


def fluid_facts() -> ProblemFacts:
    return _load("fluid_bernoulli_01")[1]


def ibp_facts() -> ProblemFacts:
    return _load("calc_ibp_01")[1]


def facts_of(script: StoredScript) -> ProblemFacts:
    """The problem a script built here was written for."""
    by_route = {_load(name)[0]["route"]: _load(name)[1] for name in _PROBLEMS}
    return by_route[script.route]


def _stored(draft: dict[str, Any], facts: ProblemFacts) -> StoredScript:
    evaluation = evaluate_script(ScriptDraft.model_validate(draft), facts, material_doc_ids=())
    assert evaluation.stored is not None, evaluation.failures
    return evaluation.stored


@cache
def fluid() -> StoredScript:
    """Speed (v2 = 4 m/s), an idea step with no formula display, pressure (P2 = 194000 Pa)."""
    return _stored(*_load("fluid_bernoulli_01"))


@cache
def fluid_numeric() -> StoredScript:
    """The same problem as two numeric steps."""
    draft, facts = _load("fluid_bernoulli_01")
    speed, idea, pressure = draft["steps"]
    pressure["covers"] = [*idea["covers"], *pressure["covers"]]
    return _stored({**draft, "steps": [speed, pressure]}, facts)


@cache
def fluid_combined() -> StoredScript:
    """One step: check 0 is v2, check 1 is P2, check 2 is an idea."""
    draft, facts = _load("fluid_bernoulli_01")
    speed, idea, pressure = draft["steps"]
    inputs = {item["symbol"]: item for item in (*speed["inputs"], *pressure["inputs"])}
    inputs.pop("v2")
    step = {
        **pressure,
        "covers": [*speed["covers"], *idea["covers"], *pressure["covers"]],
        "inputs": list(inputs.values()),
        "checks": [*speed["checks"], *pressure["checks"], *idea["checks"]],
    }
    return _stored({**draft, "steps": [step]}, facts)


@cache
def ibp() -> StoredScript:
    """Calculus: idea, symbolic v, idea, symbolic F."""
    return _stored(*_load("calc_ibp_01"))


@cache
def macro() -> StoredScript:
    """Economics: an idea step, the change (10739 billion dollars), the growth (375.56 %)."""
    return _stored(*_load("macro_real_gdp_growth"))


@cache
def conceptual() -> StoredScript:
    """Idea checks only."""
    draft, facts = _load("calc_limit_comparison_02")
    conclude = draft["steps"][3]["checks"]
    draft["steps"][2]["checks"] = conclude
    return _stored(draft, facts)


def judge(
    kind: JudgeKind = "answer", *, met: Sequence[int] = (), unmet: Sequence[int] = ()
) -> JudgeResult:
    """A judge result whose quotes have already been verified."""
    return JudgeResult(
        kind=kind,
        idea=[
            *(IdeaJudgement(check=k, verdict="right", evidence_quote="x") for k in met),
            *(IdeaJudgement(check=k, verdict="wrong", evidence_quote="x") for k in unmet),
        ],
    )


def agreeing(result: JudgeResult, readings: Readings) -> JudgeResult:
    """``result``, with a judge that agrees with code on every check it says nothing of."""
    given = {item.check for item in result.stated}
    stated = [
        StatedValue(
            check=check,
            number="",
            quote="",
            verdict="same" if verdict.is_accepted else "different",
        )
        for check, verdict in readings.numeric.items()
        if verdict is not None and verdict.outcome != "no_number" and check not in given
    ]
    return result.model_copy(update={"stated": [*result.stated, *stated]})


@dataclass(frozen=True)
class Turn:
    message: str
    result: JudgeResult | None = None


def answer(
    state: PracticeState, script: StoredScript, turn: Turn | str, *, stage: int = WALKTHROUGH
) -> Transition:
    """One answer turn, run the way the turn path runs it."""
    turn = Turn(turn) if isinstance(turn, str) else turn
    readings = read_message(state, script, turn.message)
    result = None
    if needs_judge(state, script, stage, readings):
        result = agreeing(turn.result or judge(), readings)
    return decide(state, script, stage, "answer", readings, result)


def opened(script: StoredScript, *, stage: int = WALKTHROUGH) -> Transition:
    state = new_state(script, script_sha(script))
    return decide(state, script, stage, "open", None, None)


def play(script: StoredScript, *turns: Turn | str, stage: int = WALKTHROUGH) -> list[Transition]:
    """The open turn and one transition per message, stopping at completion."""
    played = [opened(script, stage=stage)]
    for turn in turns:
        if played[-1].completes:
            break
        played.append(answer(played[-1].state, script, turn, stage=stage))
    return played
