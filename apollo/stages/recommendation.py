"""Which stage the picker preselects (contracts 5.4). Pure: plain values in and out."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, TypeGuard

from apollo.stages.model import (
    COACHED,
    EXAM,
    GUIDED,
    PRACTICE_STAGES,
    TEACH_APOLLO,
    WALKTHROUGH,
)

# Only a practice stage is ever named to the student, so only those need a name.
_PRACTICE_NAMES = {WALKTHROUGH: "Walkthrough", GUIDED: "Guided", COACHED: "Coached"}

# Grade word to (stage, reason_code), for a result at Teach Apollo and at the Exam.
_AFTER_GRADE = {
    TEACH_APOLLO: {
        "advanced": (EXAM, "apollo_advanced"),
        "intermediate": (TEACH_APOLLO, "apollo_intermediate"),
        "beginner": (COACHED, "apollo_beginner"),
    },
    EXAM: {
        "advanced": (EXAM, "exam_advanced"),
        "intermediate": (EXAM, "exam_intermediate"),
        "beginner": (TEACH_APOLLO, "exam_beginner"),
    },
}

# No reason names the recommended stage: the fallback below can move it.
_REASONS = {
    "new_concept": "You have not finished a stage on this concept yet.",
    "needed_help": "Hoot showed half or more of the steps on your last problem.",
    "same_again": "You finished your last problem, so try one more like it.",
    "apollo_advanced": "You got Advanced on your last problem.",
    "apollo_intermediate": "You got Intermediate on your last problem.",
    "apollo_beginner": "You got Beginner on your last problem.",
    "exam_advanced": "Try a harder difficulty or another concept.",
    "exam_intermediate": "You got Intermediate on your last problem.",
    "exam_beginner": "You got Beginner on your last problem.",
}


@dataclass(frozen=True)
class FinishedAttempt:
    attempt_id: int
    stage: int
    band: str | None  # the served grade word of a stage 4 or 5 result
    summary: Mapping[str, Any] | None  # practice_state.summary of a stage 1 to 3 attempt


@dataclass(frozen=True)
class Recommendation:
    stage: int
    reason_code: str
    reason: str
    harder: bool


def _is_count(value: object) -> TypeGuard[int]:
    return type(value) is int and value >= 0


def _after_practice(stage: int, summary: Mapping[str, Any] | None) -> tuple[int, str]:
    if not isinstance(summary, Mapping):
        return stage, "same_again"
    steps_total = summary.get("steps_total")
    shown = summary.get("shown")
    hinted_or_retried = summary.get("hinted_or_retried")
    if not (_is_count(steps_total) and _is_count(shown) and _is_count(hinted_or_retried)):
        return stage, "same_again"
    if steps_total == 0:
        return stage, "same_again"
    if shown == 0 and hinted_or_retried <= 1:
        return stage + 1, "clean_run"
    if shown * 2 >= steps_total:
        return max(WALKTHROUGH, stage - 1), "needed_help"
    return stage, "same_again"


def _by_the_rules(latest: FinishedAttempt | None) -> tuple[int, str]:
    if latest is None:
        return WALKTHROUGH, "new_concept"
    if latest.stage in PRACTICE_STAGES:
        return _after_practice(latest.stage, latest.summary)
    return _AFTER_GRADE[latest.stage].get(latest.band or "", (latest.stage, "same_again"))


def recommend(latest: FinishedAttempt | None, available: Sequence[int]) -> Recommendation:
    """``latest`` is the latest finished attempt on the concept. ``available``
    must hold Teach Apollo. It only moves the preselection, never removes a stage."""
    stage, reason_code = _by_the_rules(latest)
    if stage not in available:
        below = [offered for offered in available if offered < stage]
        stage = max(below) if below else min(available)
    if latest is not None and reason_code == "clean_run":
        reason = f"You finished {_PRACTICE_NAMES[latest.stage]} with little or no help."
    else:
        reason = _REASONS[reason_code]
    return Recommendation(
        stage=stage,
        reason_code=reason_code,
        reason=reason,
        harder=reason_code == "exam_advanced",
    )
