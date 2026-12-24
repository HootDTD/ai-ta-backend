"""What a session route needs to know about its session's stage."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class StageContext:
    stage: int  # 4 when the current attempt has no stage row
    attempt_id: int | None
    problem_id: int | None
    attempt_result: str | None
    session_status: str
    problem_withdrawn: bool  # the current problem has quarantined_at set
    # This user has another opened stage 1 to 3 attempt on this problem.
    practised_elsewhere: bool
    course_id: int
    concept_id: int | None
    difficulty: str | None
