"""The stage recommendation (spec "Picking a stage", contracts 5.4)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from apollo.stages.recommendation import FinishedAttempt, Recommendation, recommend

_ALL = (1, 2, 3, 4, 5)
_NAMES = {1: "Walkthrough", 2: "Guided", 3: "Coached", 4: "Teach Apollo", 5: "Exam"}


def _summary(steps_total: int, shown: int, hinted_or_retried: int) -> dict[str, int]:
    return {"steps_total": steps_total, "shown": shown, "hinted_or_retried": hinted_or_retried}


def _finished(
    stage: int, *, band: str | None = None, summary: Mapping[str, Any] | None = None
) -> FinishedAttempt:
    return FinishedAttempt(attempt_id=1, stage=stage, band=band, summary=summary)


_junk = st.none() | st.booleans() | st.integers(-3, 12) | st.sampled_from(["", "3"])
_summaries = st.none() | st.dictionaries(
    st.sampled_from(["steps_total", "shown", "hinted_or_retried", "other"]), _junk
)
_attempts = st.none() | st.builds(
    FinishedAttempt,
    attempt_id=st.integers(1, 100),
    stage=st.sampled_from(_ALL),
    band=st.sampled_from([None, "advanced", "intermediate", "beginner", "odd"]),
    summary=_summaries,
)
_available = st.sets(st.sampled_from(_ALL)).map(lambda extra: sorted(extra | {4}))


@given(latest=_attempts, available=_available)
def test_recommendation_never_removes_a_stage(
    latest: FinishedAttempt | None, available: list[int]
) -> None:
    before = list(available)

    result = recommend(latest, available)

    assert result.stage in before
    assert available == before


@pytest.mark.parametrize(
    ("latest", "stage", "reason_code", "harder"),
    [
        (None, 1, "new_concept", False),
        (_finished(1, summary=_summary(4, 0, 1)), 2, "clean_run", False),
        (_finished(3, summary=_summary(4, 0, 0)), 4, "clean_run", False),
        (_finished(2, summary=_summary(4, 2, 0)), 1, "needed_help", False),
        (_finished(1, summary=_summary(4, 4, 0)), 1, "needed_help", False),
        (_finished(2, summary=_summary(4, 1, 0)), 2, "same_again", False),
        (_finished(2, summary=_summary(4, 0, 2)), 2, "same_again", False),
        (_finished(2), 2, "same_again", False),
        (_finished(2, summary={"shown": 0, "hinted_or_retried": 0}), 2, "same_again", False),
        (_finished(2, summary=_summary(0, 0, 0)), 2, "same_again", False),
        (_finished(4, band="advanced"), 5, "apollo_advanced", False),
        (_finished(4, band="intermediate"), 4, "apollo_intermediate", False),
        (_finished(4, band="beginner"), 3, "apollo_beginner", False),
        (_finished(5, band="advanced"), 5, "exam_advanced", True),
        (_finished(5, band="intermediate"), 5, "exam_intermediate", False),
        (_finished(5, band="beginner"), 4, "exam_beginner", False),
        (_finished(4), 4, "same_again", False),
        (_finished(5, band="odd"), 5, "same_again", False),
    ],
)
def test_spec_table(
    latest: FinishedAttempt | None, stage: int, reason_code: str, harder: bool
) -> None:
    result = recommend(latest, _ALL)

    assert (result.stage, result.reason_code, result.harder) == (stage, reason_code, harder)


@pytest.mark.parametrize(
    ("latest", "available", "stage"),
    [
        (_finished(4, band="beginner"), (1, 4), 1),  # Coached is missing: below first
        (None, (4,), 4),  # nothing below Walkthrough: above
        (None, (4, 5, 2), 2),  # the nearest above, whatever the order given
        (_finished(4, band="advanced"), (1, 4), 4),
    ],
)
def test_a_stage_that_is_not_offered_falls_to_the_nearest_one(
    latest: FinishedAttempt | None, available: tuple[int, ...], stage: int
) -> None:
    assert recommend(latest, available).stage == stage


@given(latest=_attempts, available=_available)
@example(latest=_finished(1, summary=_summary(4, 4, 0)), available=list(_ALL))
def test_reason_never_names_the_target_stage(
    latest: FinishedAttempt | None, available: list[int]
) -> None:
    result: Recommendation = recommend(latest, available)

    # Only the stage the student just finished may be named, and only when the
    # rules moved them off it.
    for stage, name in _NAMES.items():
        if name in result.reason:
            assert result.reason_code == "clean_run"
            assert latest is not None and latest.stage == stage
    assert "band" not in result.reason.lower()
    assert "level" not in result.reason.lower()


@pytest.mark.parametrize("hinted_or_retried", [0, 1])
def test_clean_run_reason_is_true_with_or_without_a_hint(hinted_or_retried: int) -> None:
    clean = recommend(_finished(1, summary=_summary(4, 0, hinted_or_retried)), _ALL)

    assert clean.reason == "You finished Walkthrough with little or no help."


def test_reason_says_what_the_student_did() -> None:
    clean = recommend(_finished(1, summary=_summary(4, 0, 0)), _ALL)
    graded = recommend(_finished(4, band="beginner"), _ALL)

    assert clean.reason == "You finished Walkthrough with little or no help."
    assert graded.reason == "You got Beginner on your last problem."
