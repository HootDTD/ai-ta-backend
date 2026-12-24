"""The Exam repeat rule: which earlier graded attempts make a new one a repeat."""

from __future__ import annotations

from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import func, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.attempt_history import has_prior_graded_attempt
from apollo.persistence.models import (
    GRADED_ATTEMPT_RESULTS,
    Problem,
    ProblemAttempt,
)
from apollo.stages.tests import factories


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _problem(db: AsyncSession) -> Problem:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    return await factories.make_problem(db, concept)


async def _attempt(
    db: AsyncSession, problem: Problem, *, stage: int | None = None, result: str | None = "graded"
) -> int:
    session = await factories.make_session(
        db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, status="ended"
    )
    attempt = await factories.make_attempt(db, session, problem, result=result)
    if stage is not None:
        await factories.make_stage_row(db, attempt, stage)
    return int(attempt.id)


async def _prior(
    db: AsyncSession,
    problem: Problem,
    current: int,
    *,
    exam_only: bool = False,
    exclude_exam: bool = False,
) -> bool:
    return await has_prior_graded_attempt(
        db=db,
        user_id=TEST_USER_ID,
        course_id=TEST_SPACE_ID,
        problem_id=int(problem.id),
        exclude_attempt_id=current,
        exam_only=exam_only,
        exclude_exam=exclude_exam,
    )


def _sql(statement: Select[tuple[int]]) -> tuple[str, dict[str, object]]:
    compiled = statement.compile(dialect=postgresql.dialect())  # type: ignore[no-untyped-call]
    return str(compiled), dict(compiled.params)


async def test_default_sql_is_byte_identical_and_names_no_stage_table() -> None:
    """Off equals today: prod may not have ``stage_attempts``."""
    db = AsyncMock()
    db.execute.return_value = SimpleNamespace(scalar_one=lambda: 0)
    today = (
        select(func.count())
        .select_from(ProblemAttempt)
        .where(
            ProblemAttempt.user_id == TEST_USER_ID,
            ProblemAttempt.course_id == TEST_SPACE_ID,
            ProblemAttempt.problem_id == 7,
            ProblemAttempt.result.in_(GRADED_ATTEMPT_RESULTS),
            ProblemAttempt.id != 11,
        )
    )

    await has_prior_graded_attempt(
        db=db,
        user_id=TEST_USER_ID,
        course_id=TEST_SPACE_ID,
        problem_id=7,
        exclude_attempt_id=11,
    )

    statement = db.execute.await_args.args[0]
    assert _sql(statement) == _sql(today)
    assert "stage_attempts" not in _sql(statement)[0]


async def test_exam_only_counts_only_graded_stage_5_attempts(db: AsyncSession) -> None:
    problem = await _problem(db)
    await _attempt(db, problem)
    await _attempt(db, problem, stage=2)
    await _attempt(db, problem, stage=5, result=None)
    current = await _attempt(db, problem, stage=5, result=None)

    assert await _prior(db, problem, current, exam_only=True) is False

    await _attempt(db, problem, stage=5)

    assert await _prior(db, problem, current, exam_only=True) is True


async def test_exclude_exam_ignores_an_earlier_exam(db: AsyncSession) -> None:
    problem = await _problem(db)
    await _attempt(db, problem, stage=5)
    current = await _attempt(db, problem, result=None)

    assert await _prior(db, problem, current) is True
    assert await _prior(db, problem, current, exclude_exam=True) is False


async def test_no_stage_rows_gives_todays_answer_with_exclude_exam(db: AsyncSession) -> None:
    problem = await _problem(db)
    current = await _attempt(db, problem, result=None)

    assert await _prior(db, problem, current, exclude_exam=True) is False

    await _attempt(db, problem)

    assert await _prior(db, problem, current, exclude_exam=True) is True


async def test_both_keywords_together_is_a_value_error(db: AsyncSession) -> None:
    problem = await _problem(db)

    with pytest.raises(ValueError, match="exam_only and exclude_exam"):
        await _prior(db, problem, 1, exam_only=True, exclude_exam=True)
