"""The writes of one practice turn (contracts 6.4), on SQLite."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Result, Table, event, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import StudentProgress, TutoringMessage, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    ActionNotAllowedError,
    PracticeFinishedError,
    PracticeTurnConflictError,
    PracticeTurnInProgressError,
    SessionClosedError,
    TurnLimitReachedError,
)
from apollo.stages.practice import turn_store
from apollo.stages.practice.state import TURN_LIMIT, dump_state
from apollo.stages.practice.tests import _seed
from apollo.stages.tests import factories
from database.models import Base


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[cast(Table, StudentProgress.__table__)]
        )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _seeded(db: AsyncSession, **kwargs: Any) -> _seed.Seeded:
    return await _seed.seed(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, **kwargs)


async def _rows(db: AsyncSession, seeded: _seed.Seeded) -> list[tuple[str, str, int]]:
    result: Result[Any] = await db.execute(
        select(TutoringMessage.role, TutoringMessage.content, TutoringMessage.turn_index)
        .where(TutoringMessage.session_id == seeded.session_id)
        .order_by(TutoringMessage.turn_index)
    )
    return [(str(r.role), str(r.content), int(r.turn_index)) for r in result]


async def _stage_row(db: AsyncSession, seeded: _seed.Seeded) -> tuple[Any, ...]:
    result: Result[Any] = await db.execute(
        select(
            StageAttempt.practice_rev,
            StageAttempt.turn_claimed_at,
            StageAttempt.opened_at,
            StageAttempt.practice_state,
            StageAttempt.practice_completed_at,
            StageAttempt.xp_awarded,
        ).where(StageAttempt.attempt_id == seeded.attempt_id)
    )
    return tuple(result.one())


async def test_open_stores_hoots_opening_and_no_student_row(db: AsyncSession) -> None:
    """Contracts 6.4: ``open`` is a turn with no student row, stored as a tutor reply."""
    seeded = await _seeded(db)
    accepted = await _seed.accept(db, seeded, "open", 0)
    finished = await _seed.finish(db, seeded, accepted, _seed.transitions()[0], "Step one.")

    message = (await db.scalars(select(TutoringMessage))).one()
    assert [message.role, message.intent, message.attempt_id] == [
        "apollo",
        "hoot_tutor",
        seeded.attempt_id,
    ]
    assert message.message_metadata == {
        "tutor": {"step": 1, "action": "open", "citations": [], "usage": {}, "fallback": False}
    }
    rev, claimed, opened_at, state, completed, _ = await _stage_row(db, seeded)
    assert (rev, claimed, completed) == (2, None, None)
    assert opened_at is not None and state["step_names"]
    assert [finished.reply_id, finished.rev] == [message.id, 2]
    assert (finished.progress, finished.recap) == (None, None)


async def test_stale_rev_is_a_conflict_with_the_current_practice(db: AsyncSession) -> None:
    """Contracts 6.4 A1: an out-of-date page changes nothing and is told the current state."""
    seeded = await _seeded(db)
    await _seed.run_to_last_step(db, seeded)
    before = await _rows(db, seeded)

    with pytest.raises(PracticeTurnConflictError) as refused:
        await _seed.accept(db, seeded, "answer", 1, "194000 Pa")

    practice = refused.value.practice
    assert (practice["rev"], practice["opened"], practice["pending"]) == (4, True, None)
    assert [step["status"] for step in practice["steps"]] == ["own", "current"]
    assert await _rows(db, seeded) == before


async def test_fresh_claim_refuses_a_second_turn(db: AsyncSession) -> None:
    """Contracts 6.4: one turn at a time; the second is told Hoot is replying."""
    seeded = await _seeded(db, opened=True)
    first = await _seed.accept(db, seeded, "answer", 0, "4 m/s")

    with pytest.raises(PracticeTurnInProgressError):
        await _seed.accept(db, seeded, "answer", first.token, "4 m/s")

    assert len(await _rows(db, seeded)) == 1


async def test_retry_does_not_duplicate_student_row(db: AsyncSession) -> None:
    """Rule 22: a failed turn keeps the message, and retrying it stores nothing new."""
    seeded = await _seeded(db, opened=True)
    first = await _seed.accept(db, seeded, "answer", 0, "4 m/s")
    await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=first.token)
    rev, claimed, *_ = await _stage_row(db, seeded)
    assert (rev, claimed) == (first.token + 1, None)

    retried = await _seed.accept(db, seeded, "retry", rev)

    assert retried.student_message == first.student_message
    assert retried.student_message is not None
    assert retried.student_message["content"] == "4 m/s"
    assert await _rows(db, seeded) == [("student", "4 m/s", 0)]


async def test_retry_with_nothing_pending_is_a_conflict(db: AsyncSession) -> None:
    """Contracts 6.4: ``retry`` re-runs a pending turn only."""
    seeded = await _seeded(db, opened=True)

    with pytest.raises(PracticeTurnConflictError):
        await _seed.accept(db, seeded, "retry", 0)


async def test_refused_actions_write_nothing(db: AsyncSession) -> None:
    """Contracts 6.4 A3: the claim is undone when the action is not allowed."""
    unopened = await _seeded(db)
    with pytest.raises(ActionNotAllowedError) as refused:
        await _seed.accept(db, unopened, "answer", 0, "4 m/s")
    assert refused.value.practice["rev"] == 0
    assert (await _stage_row(db, unopened))[:2] == (0, None)

    opened_state = _seed.transitions()[0].state.model_copy(update={"turns": TURN_LIMIT})
    await db.execute(
        update(StageAttempt)
        .where(StageAttempt.attempt_id == unopened.attempt_id, StageAttempt.practice_rev == 0)
        .values(practice_state=dump_state(opened_state), opened_at=datetime.now(UTC))
        .execution_options(synchronize_session=False)
    )
    await db.commit()
    with pytest.raises(TurnLimitReachedError):
        await _seed.accept(db, unopened, "answer", 0, "4 m/s")
    assert await _rows(db, unopened) == []


async def test_ended_session_is_refused_with_nothing_written(db: AsyncSession) -> None:
    """Contracts 6.4 A2: the status is the one in the database, not the guard's copy."""
    seeded = await _seeded(db, opened=True)
    context = await _seed.context(db, seeded)
    assert context.session_status == "active"
    await db.execute(
        update(TutoringSession)
        .where(TutoringSession.id == seeded.session_id)
        .values(status="ended")
        .execution_options(synchronize_session=False)
    )
    await db.commit()

    with pytest.raises(SessionClosedError):
        await turn_store.accept_turn(
            db, context=context, action="answer", message="4 m/s", client_rev=0
        )

    assert await _rows(db, seeded) == []
    assert (await _stage_row(db, seeded))[:2] == (0, None)


async def test_every_stage_attempt_update_is_guarded_by_rev(db: AsyncSession) -> None:
    """P4 and 3.4: no write to a stage row can overwrite a newer turn's."""
    updates: list[str] = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda conn, cursor, statement, *_: (
            updates.append(statement)
            if statement.startswith("UPDATE main.stage_attempts")
            else None
        ),
    )
    seeded = await _seeded(db)
    updates.clear()
    rev = await _seed.run_to_last_step(db, seeded)
    held = await _seed.accept(db, seeded, "answer", rev, "193000 Pa")
    await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=held.token)
    await _seed.finish_problem(db, seeded, held.token + 1)

    assert len(updates) == 8  # four claims, three finishes, one release
    for statement in updates:
        where = statement.split("WHERE", 1)[1]
        assert "stage_attempts.practice_rev = ?" in where, statement


async def test_finished_attempt_never_changes(db: AsyncSession) -> None:
    """Rule 20: once complete, a turn is refused with the recap and nothing moves."""
    seeded = await _seeded(db)
    rev = await _seed.run_to_last_step(db, seeded)
    done = await _seed.finish_problem(db, seeded, rev)
    before = (await _stage_row(db, seeded), await _rows(db, seeded))

    with pytest.raises(PracticeFinishedError) as refused:
        await _seed.accept(db, seeded, "answer", done.rev, "again")
    # A turn still holding an old token cannot write either.
    stale = turn_store.AcceptedTurn(
        token=done.rev,
        state=None,
        stage=1,
        started_stage=1,
        opened=True,
        student_message=None,
        session_id=seeded.session_id,
        user_id=seeded.user_id,
    )
    with pytest.raises(PracticeTurnConflictError):
        await _seed.finish(db, seeded, stale, _seed.transitions()[1])
    await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=done.rev - 2)

    assert refused.value.recap["xp_earned"] == done.recap["xp_earned"]  # type: ignore[index]
    assert refused.value.recap["progress"]["xp_earned"] == 0
    assert refused.value.practice["finished"] is True
    assert (await _stage_row(db, seeded), await _rows(db, seeded)) == before


@pytest.mark.parametrize(("failures", "stored"), [(1, True), (3, False)])
async def test_turn_index_collision_redoes_the_transaction_three_times(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, failures: int, stored: bool
) -> None:
    """Contracts 6.4: a bounded retry backs up the row lock on the turn index."""
    seeded = await _seeded(db, opened=True)
    await factories.make_message(db, (await db.get(TutoringSession, seeded.session_id)))  # type: ignore[arg-type]
    await db.commit()
    next_index = turn_store._next_turn_index
    calls: list[int] = []

    async def _taken(db: AsyncSession, session_id: int) -> int:
        calls.append(session_id)
        return 0 if len(calls) <= failures else await next_index(db, session_id)

    monkeypatch.setattr(turn_store, "_next_turn_index", _taken)

    if stored:
        await _seed.accept(db, seeded, "answer", 0, "4 m/s")
    else:
        with pytest.raises(IntegrityError):
            await _seed.accept(db, seeded, "answer", 0, "4 m/s")

    assert len(await _rows(db, seeded)) == 1 + stored
    assert (await _stage_row(db, seeded))[0] == int(stored)


def _message(row_id: int, role: str) -> SimpleNamespace:
    return SimpleNamespace(id=row_id, role=role)


def test_pending_turn_is_an_unanswered_student_row() -> None:
    """Contracts 6.4: ``pending`` is set only when the newest row is the student's."""
    student, hoot = _message(1, "student"), _message(2, "apollo")

    assert turn_store.pending_turn([]) is None
    assert turn_store.pending_turn([student, hoot]) is None
    assert turn_store.pending_turn([hoot, student]) == {"message_id": 1, "action": "answer"}


@pytest.mark.parametrize(
    ("age", "expected"),
    [(None, False), (timedelta(seconds=5), True), (timedelta(seconds=91), False)],
)
@pytest.mark.parametrize("aware", [True, False])
def test_in_flight_is_a_fresh_claim(age: timedelta | None, expected: bool, aware: bool) -> None:
    """Contracts 6.4: a claim older than 90 s no longer counts as a turn in flight."""
    now = datetime.now(UTC)
    claimed = None if age is None else now - age
    if claimed is not None and not aware:
        claimed = claimed.replace(tzinfo=None)  # SQLite hands back naive UTC

    assert turn_store.in_flight(SimpleNamespace(turn_claimed_at=claimed), now) is expected


async def test_release_never_raises(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Contracts 6.4 D: a failed release must not hide the error that led to it."""
    monkeypatch.setattr(db, "execute", AsyncMock(side_effect=RuntimeError("database gone")))

    await turn_store.release_turn(db, attempt_id=1, token=1)

    assert "apollo_practice_release_failed attempt_id=1" in caplog.text
