"""The ``practice`` object of the turn API and the session snapshot (contracts 6.4).

Names, statuses and tries charged: no values, no script text, no score. Coached lists
only the steps already done, so nothing is shown about what is left.
"""

from __future__ import annotations

from typing import Any

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice import coached
from apollo.stages.practice.engine import next_hint
from apollo.stages.practice.state import HINT_LIMIT, PracticeState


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
    at_coached = stage == COACHED
    playing = opened and not finished
    hint = None
    if playing and state is not None:
        if at_coached:
            if not state.plan.stated:
                awaiting = "plan"
            coached_hint = coached.next_hint(state)
            hint = coached_hint[1] if coached_hint else None
        elif stage == GUIDED and state.current is not None:
            hint = next_hint(state.steps[state.current])
    if at_coached:
        steps = _done_steps(state)
    else:
        steps = _steps(state, every=stage == GUIDED)
    return {
        "rev": rev,
        "stage": stage,
        "started_stage": started_stage,
        "opened": opened,
        "finished": finished,
        "awaiting": awaiting,
        "steps": steps,
        "hints": {
            "used": state.hints_used if state else 0,
            "limit": HINT_LIMIT if at_coached else None,
        },
        "next_hint": hint,
        "can_ask_hint": hint is not None,
        "can_drop_down": playing and stage in (GUIDED, COACHED),
        "pending": pending,
        "in_flight": in_flight,
    }


def _done_steps(state: PracticeState | None) -> list[dict[str, Any]]:
    """Numbered in the order they were done, so a gap gives nothing away."""
    if state is None:
        return []
    return [
        {
            "index": number,
            "name": state.step_names[position],
            "status": state.steps[position].outcome,
            "misses": state.steps[position].misses,
        }
        for number, position in enumerate(state.done_steps, start=1)
    ]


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
            "misses": state.steps[position].misses,
        }
        for position in listed
    ]
