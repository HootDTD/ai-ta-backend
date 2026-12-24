"""Starting a practice session as ``app_runtime``, under the stage migration's
grants and policies."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import Result, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_USER_ID
from apollo.hoot_bridge.session_init import init_session_direct
from apollo.persistence.models import Concept, Problem, ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import practice
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db
from tests.database._stages_runtime_db import add_user, as_runtime, stages_session

migrated_stages_db = _stages_runtime_db.migrated_stages_db

pytestmark = pytest.mark.asyncio


async def _seed(db: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> tuple[Concept, Problem]:
    course = await factories.make_course(db)
    await add_user(db, TEST_USER_ID, int(course.id), "student")
    concept = await factories.make_concept(db, int(course.id))
    problem = await factories.make_problem(db, concept, f"p{uuid.uuid4().hex[:6]}")
    await factories.make_usable_script(db, problem)
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(course.id))
    monkeypatch.setattr(practice, "SERVED_STAGES", (1,))
    return concept, problem


async def _start(db: AsyncSession, concept: Concept, problem: Problem) -> dict[str, Any]:
    return await init_session_direct(
        db=db,
        user_id=TEST_USER_ID,
        search_space_id=int(concept.course_id),
        concept_id=int(concept.id),
        difficulty="intro",
        problem_id=str(problem.problem_code),
        stage=1,
    )


async def test_start_inserts_stage_row_as_app_runtime(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with stages_session(migrated_stages_db) as db:
        concept, problem = await _seed(db, monkeypatch)
        await as_runtime(db, TEST_USER_ID)

        started = await _start(db, concept, problem)

        rows: Result[Any] = await db.execute(
            select(
                StageAttempt.attempt_id,
                StageAttempt.problem_id,
                StageAttempt.stage,
                StageAttempt.started_stage,
            )
        )
        assert tuple(rows.one()) == (started["attempt_id"], problem.id, 1, 1)
        assert started["stage"] == 1


async def test_failed_stage_insert_leaves_no_session_or_attempt(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with stages_session(migrated_stages_db) as db:
        concept, problem = await _seed(db, monkeypatch)
        earlier = await factories.make_session(
            db, user_id=TEST_USER_ID, course_id=int(concept.course_id)
        )
        await db.execute(
            text(
                "CREATE FUNCTION app.refuse_stage_row() RETURNS trigger LANGUAGE plpgsql "
                "AS $$ BEGIN RAISE EXCEPTION 'stage row refused'; END $$"
            )
        )
        await db.execute(
            text(
                "CREATE TRIGGER refuse_stage_row BEFORE INSERT ON app.stage_attempts "
                "FOR EACH ROW EXECUTE FUNCTION app.refuse_stage_row()"
            )
        )
        earlier_id = earlier.id
        await as_runtime(db, TEST_USER_ID)

        with pytest.raises(DBAPIError, match="stage row refused"):
            await _start(db, concept, problem)
        await db.rollback()

        sessions: Result[Any] = await db.execute(select(TutoringSession.id, TutoringSession.status))
        assert [tuple(row) for row in sessions] == [(earlier_id, "active")]
        assert await db.scalar(select(func.count()).select_from(ProblemAttempt)) == 0
