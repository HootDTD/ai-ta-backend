"""Take problems out of the pool again, and retire a course from stages.

Pulling quarantines a problem and ends the live sessions on it. No attempt row
and no stage row is written, so finished marks and reports stay. Every function
takes an owner session and leaves the commit to the caller.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Result, ScalarResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem, SessionStatus, TutoringSession
from apollo.stages.authoring import jobs
from apollo.stages.guards import load_stage_context
from apollo.stages.model import TEACH_APOLLO
from apollo.stages.selection import _is_model_written

_LOG = logging.getLogger(__name__)

_RETIRED = "course_retired"


@dataclass(frozen=True)
class Counts:
    problems: int = 0  # pulled or restored
    sessions: int = 0  # active sessions ended
    jobs: int = 0  # open jobs failed


async def pull_problem(
    db: AsyncSession, *, course_id: int, problem_id: int, reason: str
) -> Counts | None:
    """Pull any one problem of the course; ``None`` when it is not the course's."""
    row: Problem | None = await db.scalar(
        select(Problem)
        .where(Problem.id == problem_id, Problem.course_id == course_id)
        .with_for_update()
    )
    if row is None:
        return None
    live: list[Problem] = [row] if row.quarantined_at is None else []
    return await _pull(db, course_id, live, reason)


async def pull_model_written(db: AsyncSession, *, course_id: int, reason: str) -> Counts:
    """Pull every model-written problem of the course that is still live."""
    result: ScalarResult[Problem] = await db.scalars(
        select(Problem)
        .where(
            Problem.course_id == course_id,
            Problem.solution_source == "generated",
            Problem.quarantined_at.is_(None),
        )
        .with_for_update()
    )
    rows = [row for row in result if _is_model_written(row.solution_source, row.provenance)]
    return await _pull(db, course_id, rows, reason)


async def restore(
    db: AsyncSession, *, course_id: int, reason: str, problem_id: int | None = None
) -> Counts:
    """Undo the pulls made for ``reason``; a problem pulled for another stays out."""
    query = select(Problem).where(
        Problem.course_id == course_id, Problem.quarantined_at.is_not(None)
    )
    if problem_id is not None:
        query = query.where(Problem.id == problem_id)
    result: ScalarResult[Problem] = await db.scalars(query.with_for_update())
    restored = 0
    # Any: the legacy Column typing rejects plain assignments.
    row: Any
    for row in result:
        provenance = dict(row.provenance or {})
        if (provenance.pop("pulled", None) or {}).get("reason") != reason:
            continue
        row.quarantined_at = None
        row.provenance = provenance
        restored += 1
    await db.flush()
    _LOG.info(
        "apollo_authoring_restored course_id=%s problems=%d reason=%s", course_id, restored, reason
    )
    return Counts(problems=restored)


async def retire_course(db: AsyncSession, *, course_id: int) -> Counts:
    """End the course's stage sessions, stop its jobs and pull its model-written
    problems, so that today's Apollo serves the pool it had before stages."""
    active: ScalarResult[int] = await db.scalars(
        select(TutoringSession.id).where(
            TutoringSession.course_id == course_id,
            TutoringSession.status == SessionStatus.active.value,
        )
    )
    staged = [
        session_id
        for session_id in active.all()
        if (await load_stage_context(db, session_id=session_id)).stage != TEACH_APOLLO
    ]
    sessions = await _end_sessions(db, TutoringSession.id.in_(staged))
    # Before the pull. An insert locks its job only when it completes it: one that
    # has done so is waited for here, so the pull sees its problem, and one that
    # has not finds its job failed and rolls back.
    failed = await jobs.fail_open_jobs(db, course_id=course_id, error=_RETIRED)
    pulled = await pull_model_written(db, course_id=course_id, reason=_RETIRED)
    return Counts(problems=pulled.problems, sessions=sessions + pulled.sessions, jobs=failed)


async def _pull(db: AsyncSession, course_id: int, rows: Sequence[Problem], reason: str) -> Counts:
    now = datetime.now(UTC)
    row: Any
    for row in rows:
        row.quarantined_at = now
        # A new dict: a change made inside the old one would not be saved.
        row.provenance = {
            **(row.provenance or {}),
            "pulled": {"at": now.isoformat(), "reason": reason},
        }
    await db.flush()
    ids = [row.id for row in rows]
    sessions = await _end_sessions(
        db,
        TutoringSession.course_id == course_id,
        TutoringSession.current_problem_id.in_(ids),
    )
    _LOG.info(
        "apollo_authoring_pulled course_id=%s problem_ids=%s sessions_ended=%d reason=%s",
        course_id,
        ids,
        sessions,
        reason,
    )
    return Counts(problems=len(rows), sessions=sessions)


async def _end_sessions(db: AsyncSession, *conditions: Any) -> int:
    """End the active sessions that match; how many."""
    result: Result[Any] = await db.execute(
        update(TutoringSession)
        .where(TutoringSession.status == SessionStatus.active.value, *conditions)
        .values(status=SessionStatus.ended.value)
        .returning(TutoringSession.id)
    )
    return len(result.all())
