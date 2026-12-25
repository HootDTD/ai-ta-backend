"""Rule 1: what module B changed in existing code does nothing new unless asked."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Table, event
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import StudentProgress
from apollo.persistence.progress_repo import apply_xp
from apollo.stages import snapshot
from apollo.stages.practice import snapshot as practice_snapshot
from apollo.stages.tests import factories
from database.models import Base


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


async def test_apply_xp_default_statements_and_commit_unchanged(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The Done path and the Exam rely on these statements and on one commit, last."""
    order: list[str] = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda conn, cursor, statement, *_: order.append(statement.split()[0]),
    )
    commit = db.commit

    async def _commit() -> None:
        order.append("COMMIT")
        await commit()

    monkeypatch.setattr(db, "commit", AsyncMock(side_effect=_commit))

    result = await apply_xp(db=db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, xp_delta=10)

    assert order == ["INSERT", "UPDATE", "UPDATE", "COMMIT"]
    assert result == {
        "xp_before": 0,
        "xp_after": 10,
        "level_before": 1,
        "level_after": 1,
        "level_up": False,
    }


async def test_snapshot_unchanged_for_a_course_with_stages_off(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A session with no stage row in an unlisted course gains no key, and the
    practice builder is never asked."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "")
    build = AsyncMock()
    monkeypatch.setattr(practice_snapshot, "build", build)
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept)
    session = await factories.make_session(
        db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)

    added = await snapshot.build_stage_snapshot(
        db, session=session, attempt_id=int(attempt.id), messages=[]
    )

    assert added == {}
    build.assert_not_awaited()
