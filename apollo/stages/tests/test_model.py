"""Stage numbers, their groupings, and which stages are served."""

from __future__ import annotations

import pytest

from apollo.stages import exam, model, practice


def test_stage_numbers_are_the_wire_values() -> None:
    assert (
        model.WALKTHROUGH,
        model.GUIDED,
        model.COACHED,
        model.TEACH_APOLLO,
        model.EXAM,
    ) == (1, 2, 3, 4, 5)


def test_stage_groups() -> None:
    assert model.PRACTICE_STAGES == (1, 2, 3)
    assert model.GRADED_STAGES == (4, 5)
    # Stage 4 is never given a row (contracts P3).
    assert model.ROW_STAGES == (1, 2, 3, 5)


def test_wave_zero_serves_only_teach_apollo() -> None:
    """No stage is offered before its routes exist. A module adding one updates this."""
    assert practice.SERVED_STAGES == (1, 2, 3)
    assert exam.SERVED_STAGES == (5,)
    assert model.implemented_stages() == (1, 2, 3, 4, 5)


def test_implemented_stages_merges_both_packages_in_order(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(practice, "SERVED_STAGES", (3, 1, 2))
    monkeypatch.setattr(exam, "SERVED_STAGES", (5,))
    assert model.implemented_stages() == (1, 2, 3, 4, 5)
