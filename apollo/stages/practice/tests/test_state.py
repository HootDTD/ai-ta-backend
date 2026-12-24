"""The stored practice state (contracts 6.3)."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from apollo.stages.practice.state import build_summary, dump_state, load_state
from apollo.stages.practice.tests import _builders as build


def test_state_round_trips_through_json() -> None:
    script = build.fluid()
    state = build.play(script, "4 m/s", "no idea", "5 Pa")[-1].state

    assert load_state(json.loads(json.dumps(dump_state(state)))) == state


@pytest.mark.parametrize("raw", [{}, None])
def test_empty_state_loads_as_none(raw: dict[str, object] | None) -> None:
    """A stage row starts with an empty JSON object: nothing has happened yet."""
    assert load_state(raw) is None


def test_a_state_with_an_unknown_key_is_refused() -> None:
    """A state written by another shape is an error, never silently trimmed."""
    raw = dump_state(build.opened(build.fluid()).state)

    with pytest.raises(ValidationError):
        load_state({**raw, "grade": "Advanced"})


def test_summary_counts_shown_and_retried_steps() -> None:
    """The recommendation reads these counts (contracts 6.3)."""
    script = build.fluid_numeric()
    state = build.play(script, "5 m/s", "4 m/s", "1 Pa", "2 Pa")[-1].state

    summary = build_summary(state)
    assert (summary.steps_total, summary.shown, summary.hinted_or_retried) == (2, 1, 1)
    assert state.summary == summary
