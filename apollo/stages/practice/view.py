"""The ``practice`` object of the turn API and the session snapshot (contracts 6.4).

Names and statuses only: no values, no script text, no score. ``steps``,
``hints`` and ``awaiting`` are Walkthrough's; stages 2 and 3 change them here.
"""

from __future__ import annotations

from typing import Any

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
    return {
        "rev": rev,
        "stage": stage,
        "started_stage": started_stage,
        "opened": opened,
        "finished": finished,
        "awaiting": awaiting,
        "steps": _steps_reached(state),
        "hints": {"used": state.hints_used if state else 0, "limit": None},
        "next_hint": None,
        "can_ask_hint": False,
        "can_drop_down": False,
        "pending": pending,
        "in_flight": in_flight,
    }


def _steps_reached(state: PracticeState | None) -> list[dict[str, Any]]:
    if state is None:
        return []
    reached = set(state.done_steps)
    if state.current is not None:
        reached.add(state.current)
    return [
        {
            "index": position + 1,
            "name": state.step_names[position],
            "status": state.steps[position].outcome or "current",
        }
        for position in sorted(reached)
    ]
