"""The `practice` object the client draws (contracts 6.4)."""

from __future__ import annotations

from typing import Any

import pytest

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tests import _builders as build
from apollo.stages.practice.view import practice_view


def _view(state: PracticeState | None, **changes: Any) -> dict[str, Any]:
    arguments: dict[str, Any] = {
        "state": state,
        "rev": 4,
        "stage": WALKTHROUGH,
        "started_stage": WALKTHROUGH,
        "opened": state is not None,
        "finished": False,
        "pending": None,
        "in_flight": False,
    }
    return practice_view(**{**arguments, **changes})


def test_walkthrough_lists_only_steps_reached() -> None:
    state = build.play(build.fluid(), "4 m/s")[-1].state
    names = state.step_names

    view = _view(state)

    assert view["steps"] == [
        {"index": 1, "name": names[0], "status": "own", "misses": 0},
        {"index": 2, "name": names[1], "status": "current", "misses": 0},
    ]
    assert (view["awaiting"], view["hints"], view["next_hint"]) == (
        "answer",
        {"used": 0, "limit": None},
        None,
    )
    assert not view["can_ask_hint"] and not view["can_drop_down"]


def test_an_attempt_not_opened_awaits_open() -> None:
    view = _view(None)

    assert (view["awaiting"], view["steps"], view["opened"]) == ("open", [], False)
    assert view["hints"] == {"used": 0, "limit": None}


def test_a_finished_attempt_awaits_nothing_and_shows_each_outcome() -> None:
    state = build.play(build.fluid_numeric(), "1 m/s", "1 m/s", "194000 Pa")[-1].state

    view = _view(state, finished=True, pending={"message_id": 9, "action": "answer"})

    assert [step["status"] for step in view["steps"]] == ["shown", "own"]
    assert view["awaiting"] is None
    assert view["pending"] == {"message_id": 9, "action": "answer"}


def test_view_has_no_grade_or_number_keys() -> None:
    """Rules 3 and 5: the object is names and statuses; no values, no score."""
    state = build.play(build.fluid_numeric(), "v2 = 4 m/s", "7 Pa")[-1].state

    view = _view(state, in_flight=True)

    assert set(view) == {
        "rev",
        "stage",
        "started_stage",
        "opened",
        "finished",
        "awaiting",
        "steps",
        "hints",
        "next_hint",
        "can_ask_hint",
        "can_drop_down",
        "pending",
        "in_flight",
    }
    assert all(set(step) == {"index", "name", "status", "misses"} for step in view["steps"])


@pytest.mark.parametrize("stage", [WALKTHROUGH, GUIDED, COACHED])
def test_each_listed_step_says_how_many_tries_it_has_been_charged(stage: int) -> None:
    script = build.fluid_numeric()
    state = build.opened(script, stage=stage).state
    steps = [state.steps[0].model_copy(update={"misses": 2, "outcome": "own"}), state.steps[1]]
    state = state.model_copy(update={"steps": steps, "done_steps": [0], "current": None})

    listed = _view(state, stage=stage)["steps"]

    assert [step["misses"] for step in listed] == ([2, 0] if stage == GUIDED else [2])
