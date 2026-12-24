"""``apply_xp(commit=...)``: the default commits as before, False leaves it to the caller."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import cast
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Table, event, select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.persistence.models import StudentProgress
from apollo.persistence.progress_repo import apply_xp
from database.models import Base

_USER = "a1000000-0000-4000-8000-0000000000c1"
_COURSE = 101


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:", execution_options={"schema_translate_map": {"app": None}}
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[cast(Table, StudentProgress.__table__)]
        )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def _xp(db: AsyncSession) -> object:
    return await db.scalar(select(StudentProgress.xp_total).where(StudentProgress.user_id == _USER))


async def test_default_commits_exactly_once_at_the_end(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 1: the Done path and the Exam rely on one commit, after every statement."""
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

    await apply_xp(db=db, user_id=_USER, course_id=_COURSE, xp_delta=10)

    assert order == ["INSERT", "UPDATE", "UPDATE", "COMMIT"]


async def test_commit_false_leaves_the_transaction_open(db: AsyncSession) -> None:
    """Rule 20: practice puts the award in the same commit as its completion marker."""
    result = await apply_xp(db=db, user_id=_USER, course_id=_COURSE, xp_delta=10, commit=False)

    assert (result["xp_before"], result["xp_after"]) == (0, 10)
    assert db.in_transaction()
    await db.rollback()
    assert await _xp(db) is None
