"""The ``practice`` object of the turn API and the session snapshot (contracts 6.4).

Names and statuses only: no values, no script text, no score. Coached still
has Walkthrough's ``steps``, ``hints``, ``next_hint`` and ``awaiting``.
"""

from __future__ import annotations

from typing import Any

from apollo.stages.model import GUIDED
from apollo.stages.practice.engine import next_hint
from apollo.stages.practice.state import PracticeState


def practice_view(
    *,
    state: PracticeState | None,
    rev: int,
    stage: int,
    started_stage: int,
    opened: bool,
    finished: bool,
    pending: dict[str, Any] | None,
    in_flight: bool,
) -> dict[str, Any]:
    """``state`` is ``None`` until the attempt is opened."""
    awaiting = None if finished else "answer" if opened else "open"
    guided = stage == GUIDED
    playing = guided and opened and not finished
    hint = None
    if playing and state is not None and state.current is not None:
        hint = next_hint(state.steps[state.current])
    return {
        "rev": rev,
        "stage": stage,
        "started_stage": started_stage,
        "opened": opened,
        "finished": finished,
        "awaiting": awaiting,
        "steps": _steps(state, every=guided),
        "hints": {"used": state.hints_used if state else 0, "limit": None},
        "next_hint": hint,
        "can_ask_hint": hint is not None,
        "can_drop_down": playing,
        "pending": pending,
        "in_flight": in_flight,
    }


def _steps(state: PracticeState | None, *, every: bool) -> list[dict[str, Any]]:
    """The steps reached, or ``every`` step with those not reached as ``todo``."""
    if state is None:
        return []
    reached = set(state.done_steps)
    if state.current is not None:
        reached.add(state.current)
    listed = range(len(state.steps)) if every else sorted(reached)
    return [
        {
            "index": position + 1,
            "name": state.step_names[position],
            "status": state.steps[position].outcome
            or ("current" if position in reached else "todo"),
        }
        for position in listed
    ]
