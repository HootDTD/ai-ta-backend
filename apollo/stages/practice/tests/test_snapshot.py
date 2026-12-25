"""What a practice session adds to the session snapshot (contracts 5.5)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any, cast

import pytest
from sqlalchemy import Table, delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import (
    ProblemAttempt,
    StudentProgress,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.stage_models import ProblemStepScript, StageAttempt
from apollo.stages import practice
from apollo.stages.practice import snapshot
from apollo.stages.practice.tests import _seed
from apollo.stages.tests import factories
from database.models import Base


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(practice, "SERVED_STAGES", (1,))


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


async def _build(db: AsyncSession, seeded: _seed.Seeded) -> dict[str, Any]:
    session = await db.get(TutoringSession, seeded.session_id, populate_existing=True)
    attempt = await db.get(ProblemAttempt, seeded.attempt_id)
    stage_row = await db.get(StageAttempt, seeded.attempt_id, populate_existing=True)
    assert session is not None and attempt is not None and stage_row is not None
    messages = (
        await db.scalars(
            select(TutoringMessage)
            .where(TutoringMessage.session_id == seeded.session_id)
            .order_by(TutoringMessage.turn_index)
        )
    ).all()
    return await snapshot.build(
        db,
        session=session,
        attempt=attempt,
        stage_row=stage_row,
        messages=messages,
    )


async def _seeded(db: AsyncSession, **kwargs: Any) -> _seed.Seeded:
    return await _seed.seed(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, **kwargs)


async def test_snapshot_before_the_opening(db: AsyncSession) -> None:
    """A stage row with an empty state and no script still loads."""
    seeded = await _seeded(db)
    await db.execute(delete(ProblemStepScript))

    out = await _build(db, seeded)

    assert set(out) == {"practice"}
    practice = out["practice"]
    assert (practice["opened"], practice["awaiting"], practice["steps"]) == (False, "open", [])
    assert (practice["pending"], practice["in_flight"]) == (None, False)


async def test_snapshot_shows_a_turn_in_flight_and_its_pending_message(db: AsyncSession) -> None:
    """Contracts 6.4: a reload during a turn waits instead of offering a retry."""
    seeded = await _seeded(db, opened=True)
    accepted = await _seed.accept(db, seeded, "answer", 0, "4 m/s")

    practice = (await _build(db, seeded))["practice"]

    assert practice["in_flight"] is True
    assert accepted.student_message is not None
    assert practice["pending"] == {
        "message_id": accepted.student_message["id"],
        "action": "answer",
    }


async def test_snapshot_of_a_finished_attempt_needs_no_script(db: AsyncSession) -> None:
    """P7: a recap stays readable after the script is gone or changed."""
    seeded = await _seeded(db)
    rev = await _seed.run_to_last_step(db, seeded)
    done = await _seed.finish_problem(db, seeded, rev)
    await db.execute(delete(ProblemStepScript))
    await db.commit()

    out = await _build(db, seeded)

    assert out["practice"]["finished"] is True
    assert out["practice"]["pending"] is None
    assert done.recap is not None
    assert out["recap"]["steps"] == done.recap["steps"]
    assert out["recap"]["progress"]["xp_earned"] == 0
    assert out["recap"]["progress"]["xp_after"] == done.recap["xp_earned"]
    assert (out["recap"]["next"]["stage"], out["recap"]["next"]["ready"]) == (1, False)


async def test_snapshot_of_a_completed_row_with_an_empty_state_still_loads(
    db: AsyncSession,
) -> None:
    """A stage row with nothing in its state never breaks the session snapshot."""
    seeded = await _seeded(db)
    await db.execute(
        update(StageAttempt)
        .where(StageAttempt.attempt_id == seeded.attempt_id, StageAttempt.practice_rev == 0)
        .values(opened_at=datetime.now(UTC), practice_completed_at=datetime.now(UTC), xp_awarded=0)
        .execution_options(synchronize_session=False)
    )

    out = await _build(db, seeded)

    assert set(out) == {"practice"}
    assert out["practice"]["finished"] is True
