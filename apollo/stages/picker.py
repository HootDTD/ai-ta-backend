"""The stage block of the problem picker (contracts 5.3).

It carries problem codes, stage numbers and the student's own grades, never
solution or script content.
"""

from __future__ import annotations

import logging
from dataclasses import asdict
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem, TutoringSession
from apollo.stages import topup_hook
from apollo.stages.history import ResumableSession
from apollo.stages.model import GRADED_STAGES, PRACTICE_STAGES, implemented_stages
from apollo.stages.recommendation import recommend
from apollo.stages.scripts import load_usable_script
from apollo.stages.selection import load_stage_pool
from config.settings import apollo_stages_generated_practice_only

_LOG = logging.getLogger(__name__)

_EMPTY_REASONS = {
    "no_problems": "There are no problems to choose from here yet.",
    "no_script": "Hoot has no steps ready for these problems yet.",
    "generated_practice_only": "The problems here are for practice only.",
}
_BEING_WRITTEN = "New ones are being written."


async def _topup_queued(
    *, course_id: int, concept_id: int, difficulty: str | None, user_id: str
) -> bool:
    try:
        return await topup_hook.request_topup(
            course_id=course_id, concept_id=concept_id, difficulty=difficulty, user_id=user_id
        )
    except Exception:  # noqa: BLE001 - the picker opens whether or not writing was queued
        _LOG.exception(
            "apollo_stage_topup_failed course_id=%s concept_id=%s", course_id, concept_id
        )
        return False


async def _can_resume(db: AsyncSession, resumable: ResumableSession) -> bool:
    """Every turn of a practice session with no usable script left is refused."""
    if resumable.stage not in PRACTICE_STAGES:
        return True
    # Not from the pool: the session may be in another concept.
    problem = await db.scalar(
        select(Problem)
        .join(TutoringSession, TutoringSession.current_problem_id == Problem.id)
        .where(TutoringSession.id == resumable.session_id)
    )
    return problem is not None and await load_usable_script(db, problem) is not None


async def build_picker(
    db: AsyncSession,
    *,
    user_id: str,
    course_id: int,
    concept_id: int,
    difficulty: str | None,
) -> dict[str, Any]:
    """``finished`` and ``recommended`` span the concept's difficulties; the
    rest follows ``difficulty``. Call only for a course with stages on."""
    pool = await load_stage_pool(db, user_id=user_id, course_id=course_id, concept_id=concept_id)
    history = pool.history
    available = implemented_stages()
    queued = await _topup_queued(
        course_id=course_id, concept_id=concept_id, difficulty=difficulty, user_id=user_id
    )
    marks = {
        problem.id: history.problems[problem.database_id]
        for problem in pool.problems
        if (difficulty is None or problem.difficulty == difficulty)
        and problem.database_id is not None
        and problem.database_id in history.problems
    }
    practice_only = apollo_stages_generated_practice_only(course_id)
    empty: dict[str, Any] = {}
    for stage in available:
        reason_code = pool.empty_reason(stage, difficulty)
        if reason_code is None:
            continue
        reason = _EMPTY_REASONS[reason_code]
        # A top-up writes problems that a practice-only course keeps to stages 1 to 3.
        writing = queued and (stage in PRACTICE_STAGES or not practice_only)
        empty[str(stage)] = {
            "reason_code": reason_code,
            "reason": f"{reason} {_BEING_WRITTEN}" if writing else reason,
            "topup_queued": writing,
            "other_difficulties": pool.other_difficulties(stage, difficulty),
        }
    payload: dict[str, Any] = {
        "available": list(available),
        "recommended": asdict(recommend(history.latest_finished.get(concept_id), available)),
        "finished": sorted(history.finished_by_concept.get(concept_id, ())),
        "offered": {
            str(stage): [problem.id for problem in pool.offered(stage, difficulty)]
            for stage in available
        },
        "done": {code: sorted(mark.finished) for code, mark in marks.items() if mark.finished},
        "started": {code: sorted(mark.started) for code, mark in marks.items() if mark.started},
        "grades": {
            str(stage): {
                code: mark.grades[stage] for code, mark in marks.items() if stage in mark.grades
            }
            for stage in GRADED_STAGES
        },
        "empty": empty,
        "sessions": {
            code: {str(stage): session_id for stage, session_id in mark.sessions.items()}
            for code, mark in marks.items()
            if mark.sessions
        },
    }
    resumable = history.resumable
    if resumable is not None and await _can_resume(db, resumable):
        payload["resume"] = {
            "session_id": resumable.session_id,
            "stage": resumable.stage,
            "problem_id": resumable.problem_code,
            "concept_id": resumable.concept_id,
            "difficulty": resumable.difficulty,
        }
    _LOG.debug(
        "apollo_stage_picker course_id=%s concept_id=%s difficulty=%s empty=%s resume=%s",
        course_id,
        concept_id,
        difficulty,
        list(empty),
        "resume" in payload,
    )
    return payload
