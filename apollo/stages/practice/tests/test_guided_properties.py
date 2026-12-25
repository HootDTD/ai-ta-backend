"""Invariants over any run of Guided turns, hints and drops."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.engine import Action, JudgeKind, JudgeResult, Transition, decide, refuse
from apollo.stages.practice.formula_names import formula_names, mentions
from apollo.stages.practice.state import MAX_REASKS, MISS_LIMIT, TURN_LIMIT, dump_state
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.tests._builders import Turn, judge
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
_PROSE = ("I don't know", "because it is level", "why?", "", "see above")
_NAMING = ("continuity", "Bernoulli gives 5 m/s", "integration by parts?", "use LCT")
_RIGHT = ("4 m/s", "194000 Pa", "v2 = 4 m/s, P2 = 194000 Pa", "v = e^x", "x*e^x - e^x + C")


def _judged(
    kind: JudgeKind, met: list[int], unmet: list[int], reason: bool, named: bool
) -> JudgeResult:
    return judge(kind, met=met, unmet=unmet).model_copy(
        update={"gave_reason": reason, "named_formula": named}
    )


_judges = st.builds(
    _judged,
    st.sampled_from(["answer", "question", "give_up", "off_topic", "hint_request"]),
    st.lists(st.integers(0, 2), max_size=2),
    st.lists(st.integers(0, 2), max_size=2),
    st.booleans(),
    st.booleans(),
)


def _answers(messages: tuple[str, ...]) -> st.SearchStrategy[tuple[Action, Turn | None]]:
    turn = st.builds(Turn, st.sampled_from(messages), _judges)
    return st.tuples(st.just("answer"), turn)


_hint: st.SearchStrategy[tuple[Action, None]] = st.just(("hint", None))
_help: st.SearchStrategy[tuple[Action, None]] = st.just(("more_help", None))


def _runs_of(messages: tuple[str, ...], *extra: st.SearchStrategy[tuple[Action, None]]):  # type: ignore[no-untyped-def]
    return st.lists(st.one_of(_answers(messages), *extra), max_size=14)


_runs = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])
_index = st.integers(0, len(_SCRIPTS) - 1)


def _played(
    script: StoredScript, moves: list[tuple[Action, Turn | None]], stage: int = GUIDED
) -> list[Transition]:
    """The moves the route would allow, from the open turn (or a Coached state)."""
    first = build.opened(script, stage=GUIDED if stage == COACHED else stage)
    if stage == COACHED:
        first = dataclasses.replace(
            first, stage=COACHED, state=first.state.model_copy(update={"current": None})
        )
    played = [first]
    for action, turn in moves:
        before = played[-1]
        state, at = before.state, before.stage
        if before.completes or refuse(
            action, stage=at, opened=True, turns=state.turns, pending=False
        ):
            continue
        if turn is not None:
            if at == COACHED:  # Coached answers are not this module's task yet
                continue
            played.append(build.answer(state, script, turn, stage=at))
        elif at != COACHED or action == "more_help":
            played.append(decide(state, script, at, action, None, None))
    return played


@_runs
@given(_index, _runs_of(_WRONG + _PROSE + _NAMING + _RIGHT, _hint))
def test_guided_step_is_shown_only_after_two_misses(
    index: int, moves: list[tuple[Action, Turn | None]]
) -> None:
    """Rule 5 at stage 2, and at most one miss a turn."""
    played = _played(_SCRIPTS[index](), moves)

    for before, after in zip(played, played[1:], strict=False):
        added = sum(s.misses for s in after.state.steps) - sum(s.misses for s in before.state.steps)
        assert added == int(after.miss)
        for step in after.state.steps:
            assert step.misses <= MISS_LIMIT
            stuck = step.reasks == MAX_REASKS  # shown after two free re-asks, no try charged
            assert step.misses < MISS_LIMIT or step.outcome == "shown"
            assert step.outcome != "shown" or step.misses == MISS_LIMIT or stuck
            assert step.outcome not in ("own", "hint") or step.reason_ok


@_runs
@given(_index, _runs_of(_WRONG + _PROSE + _NAMING + _RIGHT, _hint))
def test_formula_is_revealed_only_after_the_nudge_or_by_the_student(
    index: int, moves: list[tuple[Action, Turn | None]]
) -> None:
    """Rule 6."""
    script = _SCRIPTS[index]()
    played = [build.opened(script, stage=GUIDED)]
    said: list[str] = []
    named: set[int] = set()
    for action, turn in moves:
        state = played[-1].state
        if played[-1].completes:
            break
        current = state.current
        assert current is not None
        if turn is None:
            played.append(decide(state, script, GUIDED, action, None, None))
        else:
            said.append(turn.message)
            if any(mentions(turn.message, name) for name in formula_names(script.steps[current])):
                named.add(current)
            played.append(build.answer(state, script, turn, stage=GUIDED))
        for position, step in enumerate(played[-1].state.steps):
            if step.formula_revealed:
                assert step.nudged or position in named, said
            if position in named:
                assert step.formula_revealed, said


@_runs
@given(_index, _runs_of(_WRONG + _PROSE + _NAMING, _hint, _help))
def test_guided_transition_never_carries_an_expected_value(
    index: int, moves: list[tuple[Action, Turn | None]]
) -> None:
    """Rule 5: the engine hands on verdicts and hint levels, never the answer."""
    script = _SCRIPTS[index]()
    expected = {
        check.expected_value
        for step in script.steps
        for check in step.checks
        if isinstance(check, StoredNumericCheck)
    }

    for result in _played(script, moves):
        record = dataclasses.asdict(dataclasses.replace(result, state=None))  # type: ignore[arg-type]
        record["state"] = dump_state(result.state)
        record["state"]["script_sha"] = ""
        text = json.dumps(record)
        assert not any(f'"{value}"' in text for value in expected), text


@_runs
@given(
    _index,
    st.sampled_from([GUIDED, COACHED]),
    _runs_of(_WRONG + _PROSE + _NAMING + _RIGHT, _hint, _help),
    st.sampled_from([0, TURN_LIMIT - 4]),
)
def test_stage_never_rises(
    index: int, stage: int, moves: list[tuple[Action, Turn | None]], turns: int
) -> None:
    """Rule 21: the stage only goes down, one at a time, and every drop is recorded."""
    script = _SCRIPTS[index]()
    start = _played(script, [], stage)[0]
    start = dataclasses.replace(start, state=start.state.model_copy(update={"turns": turns}))
    played = [start]
    for action, turn in moves:
        before = played[-1]
        state, at = before.state, before.stage
        if before.completes or refuse(
            action, stage=at, opened=True, turns=state.turns, pending=False
        ):
            continue
        if turn is not None and at != COACHED:
            played.append(build.answer(state, script, turn, stage=at))
        elif turn is None and (at != COACHED or action == "more_help"):
            played.append(decide(state, script, at, action, None, None))

    for before, after in zip(played, played[1:], strict=False):
        dropped = before.stage - after.stage
        assert dropped == (1 if after.kind == "drop_down" else 0)
        assert after.stage >= WALKTHROUGH
        assert len(after.state.dropped) == len(before.state.dropped) + dropped
        assert set(before.state.done_steps) <= set(after.state.done_steps)
