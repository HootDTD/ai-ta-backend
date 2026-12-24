"""``load_stage_context`` and the refusals built on it (contracts section 4)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID, TEST_USER_ID_2
from apollo.persistence.models import Problem, ProblemAttempt, TutoringSession
from apollo.stages.errors import (
    ProblemWithdrawnError,
    SessionClosedError,
    StageError,
    StagesNotEnabledError,
    WrongStageRouteError,
)
from apollo.stages.guards import (
    StageContext,
    guard_teach_route,
    load_stage_context,
    require_stage_session,
)
from apollo.stages.tests import factories


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _session_on(
    db: AsyncSession,
    problem: Problem,
    *,
    user_id: str = TEST_USER_ID,
    status: str = "active",
    result: str | None = None,
    stage: int | None = None,
    opened: bool = False,
) -> tuple[TutoringSession, ProblemAttempt]:
    session = await factories.make_session(
        db,
        user_id=user_id,
        course_id=TEST_SPACE_ID,
        concept_id=int(problem.concept_id),
        status=status,
    )
    attempt = await factories.make_attempt(db, session, problem, result=result)
    if stage is not None:
        await factories.make_stage_row(db, attempt, stage, opened=opened)
    return session, attempt


async def _problem(db: AsyncSession, **kwargs: Any) -> Problem:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    return await factories.make_problem(db, concept, **kwargs)


async def _load(db: AsyncSession, session: TutoringSession) -> StageContext:
    await db.commit()
    return await load_stage_context(db, session_id=int(session.id))


async def test_context_is_one_statement(db: AsyncSession) -> None:
    problem = await _problem(db, difficulty="hard")
    session, attempt = await _session_on(db, problem, result="graded", stage=2, opened=True)
    await db.commit()
    db.expunge_all()
    statements: list[str] = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_args: statements.append(statement),
    )

    ctx = await load_stage_context(db, session_id=int(session.id))

    assert len(statements) == 1
    # Columns only: a handler's later row lock must not find a stale object.
    assert not db.identity_map.keys()
    assert ctx == StageContext(
        stage=2,
        attempt_id=int(attempt.id),
        problem_id=int(problem.id),
        attempt_result="graded",
        session_status="active",
        problem_withdrawn=False,
        practised_elsewhere=False,
        course_id=TEST_SPACE_ID,
        concept_id=int(problem.concept_id),
        difficulty="hard",
    )


async def test_no_row_reads_as_stage_4(db: AsyncSession) -> None:
    session, attempt = await _session_on(db, await _problem(db))

    ctx = await _load(db, session)

    assert (ctx.stage, ctx.attempt_id, ctx.practised_elsewhere) == (4, int(attempt.id), False)


async def test_session_without_an_attempt_reads_as_stage_4(db: AsyncSession) -> None:
    session = await factories.make_session(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)

    ctx = await _load(db, session)

    assert (ctx.stage, ctx.attempt_id, ctx.problem_id, ctx.difficulty) == (4, None, None, None)
    assert not ctx.problem_withdrawn and not ctx.practised_elsewhere


@pytest.mark.parametrize("stage", [1, 2, 3])
async def test_another_opened_practice_attempt_is_practised(db: AsyncSession, stage: int) -> None:
    problem = await _problem(db)
    await _session_on(db, problem, status="ended", stage=stage, opened=True)
    session, _ = await _session_on(db, problem)

    assert (await _load(db, session)).practised_elsewhere


async def test_unopened_practice_is_not_practised(db: AsyncSession) -> None:
    problem = await _problem(db)
    await _session_on(db, problem, status="ended", stage=1, opened=False)
    session, _ = await _session_on(db, problem)

    assert not (await _load(db, session)).practised_elsewhere


async def test_the_current_attempts_own_row_is_not_elsewhere(db: AsyncSession) -> None:
    session, _ = await _session_on(db, await _problem(db), stage=1, opened=True)

    assert not (await _load(db, session)).practised_elsewhere


async def test_another_students_practice_does_not_count(db: AsyncSession) -> None:
    problem = await _problem(db)
    await _session_on(db, problem, user_id=TEST_USER_ID_2, stage=1, opened=True)
    session, _ = await _session_on(db, problem)

    assert not (await _load(db, session)).practised_elsewhere


async def test_current_attempt_follows_current_problem(db: AsyncSession) -> None:
    """The newest attempt on the current problem, not the newest of the session."""
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    first = await factories.make_problem(db, concept, "p01")
    second = await factories.make_problem(db, concept, "p02")
    session, _ = await _session_on(db, first)
    newer = await factories.make_attempt(db, session, first)
    other = await factories.make_attempt(db, session, second)
    await factories.make_stage_row(db, other, 1)
    session.current_problem_id = first.id

    ctx = await _load(db, session)

    assert (ctx.stage, ctx.attempt_id, ctx.problem_id) == (4, int(newer.id), int(first.id))


async def test_a_quarantined_current_problem_is_withdrawn(db: AsyncSession) -> None:
    session, _ = await _session_on(db, await _problem(db, quarantined=True))

    assert (await _load(db, session)).problem_withdrawn


@pytest.mark.parametrize(
    ("stage", "status", "withdrawn", "write", "error"),
    [
        (2, "active", False, True, None),
        (None, "active", False, True, WrongStageRouteError),
        (5, "ended", True, True, WrongStageRouteError),
        (2, "ended", True, True, SessionClosedError),
        (2, "active", True, True, ProblemWithdrawnError),
        (2, "ended", True, False, None),
    ],
)
async def test_stage_routes_refuse_wrong_stage_then_closed_then_withdrawn(
    db: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    stage: int | None,
    status: str,
    withdrawn: bool,
    write: bool,
    error: type[StageError] | None,
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    problem = await _problem(db, quarantined=withdrawn)
    session, _ = await _session_on(db, problem, status=status, stage=stage)
    await db.commit()
    call = require_stage_session(db, session_id=int(session.id), stages=(1, 2), write=write)

    if error is None:
        assert (await call).stage == stage
    else:
        with pytest.raises(error):
            await call


async def test_stage_routes_touch_no_table_while_the_latch_is_off(db: AsyncSession) -> None:
    session, _ = await _session_on(db, await _problem(db), stage=1)
    await db.commit()
    statements: list[str] = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda _conn, _cursor, statement, *_args: statements.append(statement),
    )

    with pytest.raises(StagesNotEnabledError):
        await require_stage_session(db, session_id=int(session.id), stages=(1,), write=False)
    assert (
        await guard_teach_route(
            db, session_id=int(session.id), check_practised=True, check_withdrawn=True
        )
        is None
    )
    assert statements == []


async def test_a_refusal_is_logged_with_session_stage_and_code(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    session, _ = await _session_on(db, await _problem(db), stage=3)
    await db.commit()

    with caplog.at_level(logging.INFO), pytest.raises(WrongStageRouteError):
        await guard_teach_route(
            db, session_id=int(session.id), check_practised=False, check_withdrawn=False
        )

    assert f"session_id={session.id} stage=3 code=wrong_stage_route" in caplog.text
