"""Rows for stage tests, on SQLite and Postgres.

Every helper flushes, never commits, and returns the ORM row. On the migrated
database the user must exist first (``tests/database/_stages_runtime_db``).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, TypeVar, cast

from sqlalchemy import Table, func, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apollo.overseer.rubric import score_to_band, score_to_letter
from apollo.persistence.models import (
    Concept,
    Problem,
    ProblemAttempt,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.stage_models import (
    ProblemAuthoringJob,
    ProblemStepScript,
    StageAttempt,
)
from apollo.stages.model import EXAM
from apollo.stages.scripts import solution_fingerprint
from apollo.subjects.tests._curriculum_fixtures import seed_concept, seed_search_space
from apollo.tests.test_api_browse import _full_problem_payload, _sqlite_create_all
from database.models import Base, Course

# For create_all on SQLite, beside the tables a route harness already builds.
STAGE_TABLES = cast(
    "list[Table]",
    [StageAttempt.__table__, ProblemStepScript.__table__, ProblemAuthoringJob.__table__],
)


_Row = TypeVar("_Row")


async def create_sqlite_stage_db() -> AsyncEngine:
    """An in-memory database holding what a route on a stage session reads."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(_sqlite_create_all)
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Base.metadata.tables["app.tutoring_messages"], *STAGE_TABLES],
        )
    return engine


async def _added(db: AsyncSession, row: _Row) -> _Row:
    db.add(row)
    await db.flush()
    return row


async def make_course(db: AsyncSession) -> Course:
    """Postgres only: SQLite cannot create ``app.courses``."""
    course = await db.get(Course, await seed_search_space(db))
    assert course is not None
    return course


async def make_concept(db: AsyncSession, course_id: int) -> Concept:
    concept_id = await seed_concept(
        db,
        search_space_id=course_id,
        subject_slug="physics",
        concept_slug=f"concept_{uuid.uuid4().hex[:12]}",
    )
    concept = await db.get(Concept, concept_id)
    assert concept is not None
    return concept


async def make_problem(
    db: AsyncSession,
    concept: Concept,
    code: str = "p01",
    difficulty: str = "intro",
    *,
    model_written: bool = False,
    quarantined: bool = False,
) -> Problem:
    """A teachable problem; ``model_written`` marks it as the stages authoring would."""
    written: dict[str, Any] = {}
    if model_written:
        written = {"solution_source": "generated", "provenance": {"writer": "apollo_stages"}}
    row = Problem.from_pydantic_payload(
        _full_problem_payload(code, int(concept.id), difficulty),
        course_id=int(concept.course_id),
        concept_id=int(concept.id),
        tier=2,
        quarantined_at=datetime.now(UTC) if quarantined else None,
        **written,
    )
    return await _added(db, row)


async def make_session(
    db: AsyncSession,
    *,
    user_id: str,
    course_id: int,
    concept_id: int | None = None,
    current_problem_id: int | None = None,
    status: str = "active",
    phase: str = "TEACHING",
) -> TutoringSession:
    row = TutoringSession(
        user_id=user_id,
        search_space_id=course_id,
        concept_id=concept_id,
        current_problem_id=current_problem_id,
        status=status,
        phase=phase,
    )
    return await _added(db, row)


async def make_attempt(
    db: AsyncSession,
    session: TutoringSession,
    problem: Problem,
    *,
    result: str | None = None,
    diagnostic_report: dict[str, Any] | None = None,
) -> ProblemAttempt:
    """An attempt that becomes the session's current one."""
    session.current_problem_id = problem.id
    # Passing None would store JSON null, which the column's CHECK rejects.
    report = {} if diagnostic_report is None else {"diagnostic_report": diagnostic_report}
    row = ProblemAttempt(
        session_id=session.id,
        course_id=session.course_id,
        user_id=session.user_id,
        problem_id=problem.id,
        difficulty=problem.difficulty,
        result=result,
        **report,
    )
    return await _added(db, row)


async def make_stage_row(
    db: AsyncSession,
    attempt: ProblemAttempt,
    stage: int,
    *,
    started_stage: int | None = None,
    opened: bool = False,
    completed: bool = False,
    summary: dict[str, int] | None = None,
    report: dict[str, Any] | None = None,
) -> StageAttempt:
    """``completed`` is for practice stages (and implies opened), ``report`` for the Exam."""
    now = datetime.now(UTC)
    row = StageAttempt(
        attempt_id=attempt.id,
        course_id=attempt.course_id,
        user_id=attempt.user_id,
        problem_id=attempt.problem_id,
        stage=stage,
        started_stage=stage if started_stage is None else started_stage,
        opened_at=now if (opened or completed) and stage != EXAM else None,
        practice_completed_at=now if completed else None,
        xp_awarded=0 if completed else None,
        practice_state={} if summary is None else {"summary": summary},
        report=report,
    )
    return await _added(db, row)


async def make_usable_script(
    db: AsyncSession, problem: Problem, *, stale: bool = False
) -> ProblemStepScript:
    """A usable script row; ``stale`` pins it to an older version of the solution."""
    row = ProblemStepScript(
        problem_id=problem.id,
        course_id=problem.course_id,
        status="usable",
        script_sha="factory",
        solution_fingerprint="stale" if stale else solution_fingerprint(problem),
    )
    return await _added(db, row)


async def make_message(
    db: AsyncSession,
    session: TutoringSession,
    *,
    role: str = "student",
    content: str = "force is mass times acceleration",
    attempt_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> TutoringMessage:
    """The session's next message."""
    last = await db.scalar(
        select(func.max(TutoringMessage.turn_index)).where(TutoringMessage.session_id == session.id)
    )
    row = TutoringMessage(  # type: ignore[no-untyped-call]  # its __init__ is unannotated
        session_id=session.id,
        course_id=session.course_id,
        attempt_id=attempt_id,
        role=role,
        content=content,
        turn_index=0 if last is None else last + 1,
        message_metadata=metadata,
    )
    return await _added(db, row)


def graded_report(score: int) -> dict[str, Any]:
    """The part of a stored ``diagnostic_report`` that the grade readers use."""
    return {
        "served_overall": {
            "score": score,
            "letter": score_to_letter(score),
            "band": score_to_band(score),
        },
        "narrative": "Good start.",
    }
