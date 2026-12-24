"""Invariants over any run of Coached turns and hints, whatever the judge says."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apollo.stages.model import COACHED
from apollo.stages.practice.engine import (
    IdeaJudgement,
    JudgeKind,
    JudgeResult,
    Said,
    StatedValue,
    StepReason,
    Transition,
    decide,
)
from apollo.stages.practice.state import HINT_LIMIT, dump_state
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.script_schema import StoredNumericCheck, StoredScript

_SCRIPTS: tuple[Callable[[], StoredScript], ...] = (
    build.fluid,
    build.fluid_numeric,
    build.fluid_combined,
    build.ibp,
    build.conceptual,
)
# None of these is an expected value of any numeric check above.
_WRONG = ("5 m/s", "7 Pa", "4 furlongs", "12 or 13", "v2 = 9 m/s", "x^2", "6 Pa")
_PROSE = ("I don't know", "because it is level", "why?", "")
_RIGHT = ("4 m/s", "194000 Pa", "v2 = 4 m/s, P2 = 194000 Pa", "v = e^x", "x*e^x - e^x + C")
_NUMBERS = (("4", "m/s"), ("194000", "Pa"), ("5", "m/s"), ("7", "Pa"), ("9", ""))


def _judged(
    kind: JudgeKind,
    matched: int | None,
    stated: list[tuple[int, tuple[str, str], Said]],
    reasons: list[int],
    met: list[int],
    unmet: list[int],
    plan: str | None,
    verifiable: bool,
) -> JudgeResult:
    return JudgeResult(
        kind=kind,
        matched_step=matched,
        stated=[
            StatedValue(check=k, number=n, unit=u, quote=n, verdict=said)
            for k, (n, u), said in stated
        ],
        reasons=[StepReason(step=step, quote="x") for step in reasons],
        idea=[
            *(IdeaJudgement(check=k, verdict="right", evidence_quote="x") for k in met),
            *(IdeaJudgement(check=k, verdict="wrong", evidence_quote="x") for k in unmet),
        ],
        plan_verdict=plan,  # type: ignore[arg-type]
        verifiable=verifiable,
    )


_checks = st.integers(0, 4)
_judges = st.builds(
    _judged,
    st.sampled_from(["answer", "question", "give_up", "off_topic", "hint_request"]),
    st.none() | st.integers(0, 4),
    st.lists(
        st.tuples(
            _checks, st.sampled_from(_NUMBERS), st.sampled_from(["same", "different", "unclear"])
        ),
        max_size=2,
    ),
    st.lists(st.integers(0, 3), max_size=3),
    st.lists(_checks, max_size=2),
    st.lists(_checks, max_size=2),
    st.sampled_from([None, "reaches", "fails", "unclear"]),
    st.booleans(),
)


def _runs_of(messages: tuple[str, ...]) -> st.SearchStrategy[list[Turn | None]]:
    """``None`` is a press of the hint control."""
    return st.lists(st.none() | st.builds(Turn, st.sampled_from(messages), _judges), max_size=14)


_runs = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
_index = st.integers(0, len(_SCRIPTS) - 1)


def _played(script: StoredScript, moves: list[Turn | None]) -> list[tuple[Turn | None, Transition]]:
    played: list[tuple[Turn | None, Transition]] = [(None, build.opened(script, stage=COACHED))]
    for turn in moves:
        _, before = played[-1]
        if before.completes:
            break
        after = (
            decide(before.state, script, COACHED, "hint", None, None)
            if turn is None
            else build.answer(before.state, script, turn, stage=COACHED)
        )
        played.append((turn, after))
    return played


@_runs
@given(_index, _runs_of(_WRONG + _PROSE + _RIGHT))
def test_coached_numeric_miss_only_created_by_code(index: int, moves: list[Turn | None]) -> None:
    """Rule 9 at stage 3, and at most one miss a turn."""
    script = _SCRIPTS[index]()
    played = _played(script, moves)

    for (_, before), (turn, after) in zip(played, played[1:], strict=False):
        added = sum(s.misses for s in after.state.steps) - sum(s.misses for s in before.state.steps)
        assert added == int(after.miss)
        if after.miss:
            assert turn is not None and turn.result is not None
            assert turn.result.kind in ("answer", "give_up")
        charged = [v for v in after.verdicts if v.outcome in ("wrong", "wrong_unit")]
        if any(
            isinstance(script.steps[after.step or 0].checks[v.check], StoredNumericCheck)
            for v in charged
        ):
            assert after.miss and turn is not None and turn.result is not None
            assert after.step is not None and after.step == turn.result.matched_step
            assert any(item.verdict == "different" for item in turn.result.stated)
        if after.miss:
            assert turn is not None and turn.result is not None
            gave_up = turn.result.kind == "give_up"
            assert gave_up or charged or any(v.outcome == "unmet" for v in after.verdicts)


@_runs
@given(_index, _runs_of(_WRONG + _PROSE + _RIGHT))
def test_coached_never_marks_a_step_shown_and_never_spends_more_than_three_hints(
    index: int, moves: list[Turn | None]
) -> None:
    """Rule 5 at stage 3, and the spec's three hints."""
    script = _SCRIPTS[index]()

    for _, result in _played(script, moves):
        state = result.state
        assert state.current is None and result.stage == COACHED
        assert all(step.outcome != "shown" for step in state.steps)
        assert state.hints_used == sum(step.hints for step in state.steps) <= HINT_LIMIT
        assert sorted(state.done_steps) == [
            p for p, step in enumerate(state.steps) if step.outcome is not None
        ]
        for step in (state.steps[p] for p in state.done_steps):
            # Only the final answer closes a step the student gave no reason for.
            assert step.reason_ok or step.own_route or (step.outcome == "hint" and result.completes)
        assert result.completes == (len(state.done_steps) == len(state.steps))


@_runs
@given(_index, _runs_of(_WRONG + _PROSE))
def test_coached_transition_never_carries_an_expected_value(
    index: int, moves: list[Turn | None]
) -> None:
    """Rule 5: the engine hands on verdicts and hint levels, never the answer."""
    script = _SCRIPTS[index]()
    expected = {
        check.expected_value
        for step in script.steps
        for check in step.checks
        if isinstance(check, StoredNumericCheck)
    }
    # The judge may transcribe only what the student wrote, and none of this is right.
    wrong = [
        turn
        if turn is None or turn.result is None
        else Turn(
            turn.message,
            turn.result.model_copy(
                update={
                    "stated": [
                        s for s in turn.result.stated if f"{s.number} {s.unit}" in turn.message
                    ]
                }
            ),
        )
        for turn in moves
    ]

    for _, result in _played(script, wrong):
        record = dataclasses.asdict(dataclasses.replace(result, state=None))  # type: ignore[arg-type]
        record["state"] = dump_state(result.state)
        record["state"]["script_sha"] = ""
        text = json.dumps(record)
        assert not any(f'"{value}"' in text for value in expected), text
