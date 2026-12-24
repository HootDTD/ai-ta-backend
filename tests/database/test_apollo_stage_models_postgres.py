"""ORM round trips for the stage models on the shared ``create_all`` harness.

Behaviour against the migration DDL (CHECKs, RLS, grants) is in
``test_apollo_stages_migration.py``.
"""

from __future__ import annotations

import subprocess
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.dialects.postgresql import insert

from apollo.persistence.models import Concept, Problem, ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import (
    ProblemAuthoringJob,
    ProblemStepScript,
    StageAttempt,
)
from database.models import Course
from tests.database.test_apollo_stages_migration import (
    COLUMN_DEFAULTS,
    FOREIGN_KEY_ACTIONS,
    FOREIGN_KEY_ACTIONS_SQL,
)

pytestmark = pytest.mark.integration

_REPO = Path(__file__).resolve().parents[2]
_USER = "a0000000-0000-4000-8000-000000000001"


async def _parents(db) -> tuple[Course, Concept, Problem, ProblemAttempt]:
    tag = uuid.uuid4().hex[:10]
    course = Course(name=tag, slug=tag, subject_name="Physics")
    db.add(course)
    await db.flush()
    concept = Concept(
        course_id=course.id,
        subject_slug="physics",
        subject_display_name="Physics",
        slug=tag,
        display_name=tag,
    )
    db.add(concept)
    await db.flush()
    problem = Problem(
        course_id=course.id,
        concept_id=concept.id,
        problem_code="p01",
        difficulty="intro",
        problem_text="solve",
        reference_solution={},
    )
    activity = TutoringSession(user_id=_USER, search_space_id=course.id, phase="TEACHING")
    db.add_all([problem, activity])
    await db.flush()
    attempt = ProblemAttempt(
        course_id=course.id,
        user_id=_USER,
        session_id=activity.id,
        problem_id=problem.id,
        difficulty="intro",
    )
    db.add(attempt)
    await db.flush()
    return course, concept, problem, attempt


async def test_stage_attempt_round_trip_and_compare_and_swap(db_session):
    course, _, problem, attempt = await _parents(db_session)
    attempt_id = attempt.id  # expire_all() below would make this a lazy load
    db_session.add(
        StageAttempt(
            attempt_id=attempt.id,
            course_id=course.id,
            user_id=_USER,
            problem_id=problem.id,
            stage=2,
            started_stage=2,
        )
    )
    await db_session.commit()
    db_session.expire_all()
    row = (await db_session.execute(select(StageAttempt))).scalar_one()
    assert (row.practice_state, row.practice_rev, row.report) == ({}, 0, None)
    assert row.user_id == _USER  # a str, as on the rest of the ORM, not a UUID
    assert row.created_at and row.updated_at
    before = row.updated_at

    def swap(seen: int):
        return (
            update(StageAttempt)
            .where(StageAttempt.attempt_id == attempt_id, StageAttempt.practice_rev == seen)
            .values(
                practice_rev=seen + 1,
                practice_state={"steps": [1]},
                turn_claimed_at=datetime.now(UTC),
                report=None,
            )
            .execution_options(synchronize_session=False)
        )

    assert (await db_session.execute(swap(0))).rowcount == 1
    assert (await db_session.execute(swap(0))).rowcount == 0
    db_session.expire_all()
    row = (await db_session.execute(select(StageAttempt))).scalar_one()
    assert (row.practice_rev, row.practice_state) == (1, {"steps": [1]})
    assert row.updated_at > before
    # None must be SQL NULL: JSON null violates the migration's report CHECK.
    assert await db_session.scalar(text("SELECT report IS NULL FROM app.stage_attempts"))


async def test_step_script_round_trip(db_session):
    course, _, problem, _ = await _parents(db_session)
    db_session.add(
        ProblemStepScript(
            problem_id=problem.id,
            course_id=course.id,
            status="unusable",
            unusable_reason="no steps",
            script_sha="sha",
            solution_fingerprint="fp",
        )
    )
    await db_session.commit()
    db_session.expire_all()
    row = (await db_session.execute(select(ProblemStepScript))).scalar_one()
    assert (row.script, row.status, row.unusable_reason) == ({}, "unusable", "no steps")


async def test_job_round_trip_uses_the_queue_defaults(db_session):
    course, concept, _, _ = await _parents(db_session)
    db_session.add(
        ProblemAuthoringJob(
            course_id=course.id, concept_id=concept.id, difficulty="hard", kind="problem"
        )
    )
    await db_session.commit()
    db_session.expire_all()
    job = (await db_session.execute(select(ProblemAuthoringJob))).scalar_one()
    assert (job.state, job.slot, job.attempt_count, job.llm_calls) == ("queued", 0, 0, 0)
    assert job.llm_cost_usd == Decimal("0")


@pytest.mark.parametrize("kind", ["problem", "step_script"])
async def test_enqueue_is_deduplicated_on_one_connection(db_session, kind):
    """The ORM-declared partial index dedupes like the migration's."""
    course, concept, problem, _ = await _parents(db_session)
    statement = (
        insert(ProblemAuthoringJob)
        .values(
            course_id=course.id,
            concept_id=concept.id,
            difficulty="intro",
            kind=kind,
            problem_id=problem.id if kind == "step_script" else None,
        )
        .on_conflict_do_nothing()
    )
    inserted = [(await db_session.execute(statement)).rowcount for _ in range(8)]
    assert inserted == [1, 0, 0, 0, 0, 0, 0, 0]
    # A claimed job still holds its slot.
    await db_session.execute(update(ProblemAuthoringJob).values(state="processing"))
    assert (await db_session.execute(statement)).rowcount == 0
    # A finished job frees its slot.
    await db_session.execute(update(ProblemAuthoringJob).values(state="completed"))
    assert (await db_session.execute(statement)).rowcount == 1


async def test_create_all_builds_the_migrations_delete_actions_and_defaults(db_session):
    """Later modules test against this harness, not against the migration."""
    actions = await db_session.execute(text(FOREIGN_KEY_ACTIONS_SQL))
    # The ORM declares no FK on user_id.
    assert {tuple(row) for row in actions} == {
        fk for fk in FOREIGN_KEY_ACTIONS if fk[1] != "user_id"
    }
    # ``id`` is a serial here and an identity column in the migration.
    defaults = await db_session.execute(
        text(
            "SELECT table_name, column_name, column_default FROM information_schema.columns "
            "WHERE table_name IN "
            "('stage_attempts', 'problem_step_scripts', 'problem_authoring_jobs') "
            "AND column_default IS NOT NULL AND column_name <> 'id'"
        )
    )
    assert {tuple(row) for row in defaults} == COLUMN_DEFAULTS


@pytest.mark.parametrize(
    "first_import", ["apollo.persistence.models", "apollo.persistence.stage_models"]
)
def test_either_import_registers_the_stage_tables(first_import):
    """``create_all`` harnesses only see tables whose module was imported."""
    program = (
        f"import {first_import}\n"
        "from database.models import Base\n"
        "assert {'app.stage_attempts', 'internal.problem_step_scripts', "
        "'internal.problem_authoring_jobs'} <= set(Base.metadata.tables)\n"
    )
    subprocess.run([sys.executable, "-c", program], cwd=_REPO, check=True)
