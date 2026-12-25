"""Invariants over any run of Walkthrough turns."""

from __future__ import annotations

import dataclasses
import json
from collections.abc import Callable

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from apollo.stages.practice.engine import Transition
from apollo.stages.practice.state import MAX_REASKS, MISS_LIMIT, dump_state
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
_WRONG = ("5 m/s", "7 Pa", "4 furlongs", "12 or 13", "v2 = 9 m/s", "x^2", "P2 = 3 Pa", "6 Pa")
_PROSE = ("I don't know", "because it is level", "why?", "", "see above")
_RIGHT = ("4 m/s", "194000 Pa", "v2 = 4 m/s, P2 = 194000 Pa", "v = e^x", "x*e^x - e^x + C")

_judges = st.builds(
    lambda kind, met, unmet: judge(kind, met=met, unmet=unmet),
    st.sampled_from(["answer", "question", "give_up", "off_topic", "hint_request"]),
    st.lists(st.integers(0, 2), max_size=2),
    st.lists(st.integers(0, 2), max_size=2),
)


def _turns(messages: tuple[str, ...]) -> st.SearchStrategy[list[Turn]]:
    return st.lists(st.builds(Turn, st.sampled_from(messages), _judges), max_size=12)


_runs = settings(max_examples=150, deadline=None, suppress_health_check=[HealthCheck.too_slow])


def _played(index: int, turns: list[Turn]) -> list[Transition]:
    return build.play(_SCRIPTS[index](), *turns)


_index = st.integers(0, len(_SCRIPTS) - 1)


@_runs
@given(_index, _turns(_WRONG + _PROSE + _RIGHT))
def test_one_miss_at_most_per_turn(index: int, turns: list[Turn]) -> None:
    played = _played(index, turns)

    for before, after in zip(played, played[1:], strict=False):
        added = sum(s.misses for s in after.state.steps) - sum(s.misses for s in before.state.steps)
        assert added == int(after.miss)
        assert after.state.turns == before.state.turns + 1


@_runs
@given(_index, _turns(_WRONG + _PROSE + _RIGHT))
def test_done_steps_only_grow_and_current_never_goes_back(index: int, turns: list[Turn]) -> None:
    played = _played(index, turns)

    for before, after in zip(played, played[1:], strict=False):
        assert set(before.state.done_steps) <= set(after.state.done_steps)
        assert after.completes == (after.state.current is None)
        if after.state.current is not None:
            assert before.state.current is not None
            assert after.state.current >= before.state.current
            assert after.state.current not in after.state.done_steps


@_runs
@given(_index, _turns(_WRONG + _PROSE + _RIGHT))
def test_step_is_shown_only_after_two_misses(index: int, turns: list[Turn]) -> None:
    """Rule 5: two misses show a step, and so does a third re-ask in a row, which
    charges nothing (owner decision, 2026-12-24)."""
    for result in _played(index, turns):
        for step in result.state.steps:
            assert step.misses <= MISS_LIMIT and step.reasks <= MAX_REASKS
            gave_up_asking = step.outcome == "shown" and step.reasks == MAX_REASKS
            assert (step.outcome == "shown") == (step.misses == MISS_LIMIT) or gave_up_asking


@_runs
@given(_index, _turns(_WRONG + _PROSE))
def test_transition_never_carries_an_expected_value(index: int, turns: list[Turn]) -> None:
    """Rule 5: the engine hands on verdicts, never the answer."""
    script = _SCRIPTS[index]()
    expected = {
        check.expected_value
        for step in script.steps
        for check in step.checks
        if isinstance(check, StoredNumericCheck)
    }

    for result in _played(index, turns):
        record = dataclasses.asdict(dataclasses.replace(result, state=None))  # type: ignore[arg-type]
        record["state"] = dump_state(result.state)
        record["state"]["script_sha"] = ""
        text = json.dumps(record)
        assert not any(f'"{value}"' in text for value in expected), text
