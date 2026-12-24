"""Stage numbers and the app-layer mirrors of the stage tables' CHECK enums."""

from __future__ import annotations

from typing import get_args

from apollo.schemas.problem import Difficulty
from apollo.stages import exam, practice

WALKTHROUGH = 1
GUIDED = 2
COACHED = 3
TEACH_APOLLO = 4
EXAM = 5

PRACTICE_STAGES = (WALKTHROUGH, GUIDED, COACHED)
GRADED_STAGES = (TEACH_APOLLO, EXAM)
# Teach Apollo never gets a stage row: "no row" reads as stage 4.
ROW_STAGES = (*PRACTICE_STAGES, EXAM)

# Each equals one CHECK in supabase/migrations/20261223120000_apollo_stages.sql.
SCRIPT_STATUSES = ("usable", "unusable")
DIFFICULTIES: tuple[str, ...] = get_args(Difficulty)
JOB_KINDS = ("problem", "step_script")
JOB_STATES = ("queued", "processing", "completed", "discarded", "failed")


def implemented_stages() -> tuple[int, ...]:
    """Stages this build can serve, lowest first."""
    return tuple(sorted((TEACH_APOLLO, *practice.SERVED_STAGES, *exam.SERVED_STAGES)))
