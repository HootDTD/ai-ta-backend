"""The recap of an attempt that started Coached (contracts 6.6)."""

from __future__ import annotations

from typing import Any

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice.finish import build_recap
from apollo.stages.practice.state import PracticeState, StepState
from apollo.stages.practice.tests import _builders as build


def _recap(state: PracticeState, stage: int) -> dict[str, Any]:
    return build_recap(state, build.fluid(), stage, COACHED, 30, False, (1, 2, 3, 4))


def _closed(*steps: StepState) -> PracticeState:
    state = build.opened(build.fluid(), stage=COACHED).state
    return state.model_copy(update={"steps": list(steps)})


def test_own_route_is_one_row() -> None:
    state = _closed(
        StepState(outcome="own", own_route=True),
        StepState(outcome="hint"),
        StepState(outcome="own", own_route=True),
    )

    rows = _recap(state, COACHED)["steps"]

    assert rows == [
        {"index": 1, "name": "Your own route", "outcome": "own"},
        {"index": 2, "name": state.step_names[1], "outcome": "hint"},
    ]


def test_mistake_before_a_drop_is_still_in_the_recap() -> None:
    state = _closed(
        StepState(outcome="own", retried=True),  # its misses were reset by the drop
        StepState(outcome="own", misses=1),
        StepState(outcome="own"),
    )

    mistakes = _recap(state, GUIDED)["mistakes"]

    assert mistakes == [step.usual_mistake for step in build.fluid().steps[:2]]
