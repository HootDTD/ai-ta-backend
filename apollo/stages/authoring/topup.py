"""Queue new problems when a student is running out of them.

Runs inside a student request: one count and one insert, on an owner session,
since the request's own role has no grant on the queue.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

from sqlalchemy import Result, exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Concept, Problem, ProblemAttempt
from apollo.stages.authoring.jobs import enqueue
from config.settings import apollo_stages_authoring_enabled_for_course
from database.session import get_async_session

_LOG = logging.getLogger(__name__)

SessionFactory = Callable[[], AbstractAsyncContextManager[AsyncSession]]

_WANTED_UNSEEN = 2
_TIMEOUT_S = 3.0


async def schedule_topup(
    *,
    course_id: int,
    concept_id: int,
    difficulty: str | None,
    user_id: str,
    session_factory: SessionFactory = get_async_session,
) -> bool:
    """Whether the student is short of unseen problems, and so writing is queued.

    With no difficulty, each one the concept has teachable problems at. True
    also when the job was already open.
    """
    if not apollo_stages_authoring_enabled_for_course(course_id):
        return False
    return await asyncio.wait_for(
        _queue_shortfall(session_factory, course_id, concept_id, difficulty, user_id), _TIMEOUT_S
    )


async def _queue_shortfall(
    session_factory: SessionFactory,
    course_id: int,
    concept_id: int,
    difficulty: str | None,
    user_id: str,
) -> bool:
    async with session_factory() as db:
        # The callers pass a request's concept_id on unchecked.
        owned = await db.scalar(
            select(Concept.id).where(Concept.id == concept_id, Concept.course_id == course_id)
        )
        if owned is None:
            _LOG.warning(
                "apollo_topup_foreign_concept course_id=%s concept_id=%s", course_id, concept_id
            )
            return False
        seen = exists().where(
            ProblemAttempt.problem_id == Problem.id, ProblemAttempt.user_id == user_id
        )
        rows: Result[Any] = await db.execute(
            select(Problem.difficulty, func.count().filter(~seen))
            .where(
                Problem.course_id == course_id,
                Problem.concept_id == concept_id,
                Problem.tier == 2,
                Problem.quarantined_at.is_(None),
            )
            .group_by(Problem.difficulty)
        )
        unseen = {level: count for level, count in rows}
        short = False
        for level in sorted(unseen) if difficulty is None else (difficulty,):
            missing = _WANTED_UNSEEN - unseen.get(level, 0)
            if missing > 0:
                short = True
                await enqueue(
                    db,
                    course_id=course_id,
                    concept_id=concept_id,
                    difficulty=level,
                    slots=missing,
                )
        await db.commit()
    return short
