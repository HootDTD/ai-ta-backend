"""Rule 15: a real finished Walkthrough moves no number a teacher reads.

The hand-made rows of ``test_apollo_stage_projections_postgres`` prove the filter;
this one writes what the turn path writes: messages, state, XP and the phase.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import StudentProgress, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.projections.classroom import mastery_heatmap, struggle_signals
from apollo.projections.performance import class_performance
from apollo.stages.practice.tests import _seed
from tests.database import test_apollo_stage_projections_postgres as projections

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _stages_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _teacher_reads(db: AsyncSession, course_id: int) -> list[Any]:
    return [
        await class_performance(db, search_space_id=course_id),
        await mastery_heatmap(db, search_space_id=course_id),
        await struggle_signals(db, search_space_id=course_id),
    ]


async def test_teacher_performance_unchanged_by_practice(db_session: AsyncSession) -> None:
    cls = await projections._teach_apollo_class(db_session)
    # One active session per student and course: the practice one replaces it.
    weak = cls.sessions[projections._WEAK].id
    await db_session.execute(
        update(TutoringSession).where(TutoringSession.id == weak).values(status="ended")
    )
    await db_session.commit()
    before = await _teacher_reads(db_session, cls.course_id)

    seeded = await _seed.seed_scripted(
        db_session, user_id=projections._WEAK, course_id=cls.course_id
    )
    rev = await _seed.run_to_last_step(db_session, seeded)
    await _seed.finish_problem(db_session, seeded, rev)

    completed = await db_session.scalar(
        select(StageAttempt.practice_completed_at).where(
            StageAttempt.attempt_id == seeded.attempt_id
        )
    )
    xp = await db_session.scalar(
        select(StudentProgress.xp_total).where(StudentProgress.user_id == projections._WEAK)
    )
    assert completed is not None and xp
    assert await _teacher_reads(db_session, cls.course_id) == before
