"""The shared stage factories and the migrated-database helper, on real Postgres."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text

from apollo.overseer.problem_selector import list_problems_for_concept
from apollo.persistence.models import TutoringMessage
from apollo.persistence.stage_models import ProblemStepScript, StageAttempt
from apollo.stages.scripts import load_usable_script
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db


async def _build_every_row_kind(db, user_id: str, course_id: int) -> None:
    """One row of every kind a later module seeds, then the reads that judge them."""
    concept = await factories.make_concept(db, course_id)
    plain = await factories.make_problem(db, concept, "p01")
    written = await factories.make_problem(db, concept, "p02", "hard", model_written=True)
    pulled = await factories.make_problem(db, concept, "p03", quarantined=True)

    pool = await list_problems_for_concept(
        db, concept_id=int(concept.id), search_space_id=course_id
    )
    assert sorted(p.id for p in pool) == ["p01", "p02"]
    assert (written.solution_source, written.provenance) == (
        "generated",
        {"writer": "apollo_stages"},
    )
    assert pulled.quarantined_at is not None

    await factories.make_usable_script(db, plain)
    await factories.make_usable_script(db, written, stale=True)
    assert await load_usable_script(db, plain) is not None
    assert await load_usable_script(db, written) is None
    assert await db.scalar(select(func.count()).select_from(ProblemStepScript)) == 2

    session = await factories.make_session(
        db, user_id=user_id, course_id=course_id, concept_id=int(concept.id)
    )
    ended = await factories.make_session(
        db, user_id=user_id, course_id=course_id, status="ended", phase="REPORT"
    )
    graded = await factories.make_attempt(
        db, ended, plain, result="graded", diagnostic_report=factories.graded_report(82)
    )
    assert graded.diagnostic_report["served_overall"] == {
        "score": 82,
        "letter": "B+",
        "band": "intermediate",
    }

    async def stage_row(problem, stage, **kwargs) -> StageAttempt:
        attempt = await factories.make_attempt(db, session, problem)
        return await factories.make_stage_row(db, attempt, stage, **kwargs)

    unopened = await stage_row(plain, 1)
    finished = await stage_row(
        written,
        2,
        started_stage=3,
        completed=True,
        summary={"steps_total": 4, "shown": 0, "hinted_or_retried": 1},
    )
    exam = await stage_row(pulled, 5, report={"topics": []})
    assert (unopened.opened_at, unopened.practice_completed_at) == (None, None)
    assert (finished.stage, finished.started_stage, finished.xp_awarded) == (2, 3, 0)
    assert finished.opened_at is not None
    assert finished.practice_state["summary"]["steps_total"] == 4
    assert (exam.stage, exam.started_stage, exam.report) == (5, 5, {"topics": []})

    for role in ("student", "apollo"):
        await factories.make_message(db, session, role=role)
    turns = await db.scalars(
        select(TutoringMessage.turn_index)
        .where(TutoringMessage.session_id == session.id)
        .order_by(TutoringMessage.turn_index)
    )
    assert list(turns) == [0, 1]


async def test_factories_build_every_row_kind(db_session):
    course = await factories.make_course(db_session)
    await _build_every_row_kind(db_session, str(uuid.uuid4()), course.id)


async def test_factories_work_on_the_migrated_database(migrated_stages_db):
    """The pinned chain adds the CHECKs and foreign keys that create_all lacks."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        user_id = str(uuid.uuid4())
        await _stages_runtime_db.add_user(db, user_id, course.id, "student")
        await _build_every_row_kind(db, user_id, course.id)


async def test_runtime_role_survives_a_commit_and_a_rollback(migrated_stages_db):
    """A handler that commits or rolls back must stay under RLS for its next read."""
    whoami = text("SELECT current_user, current_setting('request.jwt.claims', true)::json->>'sub'")
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        owner = await db.scalar(text("SELECT current_user"))
        course = await factories.make_course(db)
        user_id = str(uuid.uuid4())
        await _stages_runtime_db.add_user(db, user_id, course.id, "student")

        await _stages_runtime_db.as_runtime(db, user_id)
        runtime = ("app_runtime", user_id)
        assert (await db.execute(whoami)).one() == runtime
        await db.commit()
        assert (await db.execute(whoami)).one() == runtime
        await db.rollback()
        assert (await db.execute(whoami)).one() == runtime

        await _stages_runtime_db.as_owner(db)
        assert await db.scalar(text("SELECT current_user")) == owner
        await db.rollback()
        assert await db.scalar(text("SELECT current_user")) == owner
