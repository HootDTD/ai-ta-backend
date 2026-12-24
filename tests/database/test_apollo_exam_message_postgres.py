"""Exam messages against each other and against a submit, on real Postgres.

SQLite ignores row locks, so only independent committing connections can show
that a message is either in the transcript the grader reads or refused.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlalchemy import Result, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apollo.errors import SessionFrozenError
from apollo.handlers.done import _claim_grading_slot
from apollo.persistence.models import SessionPhase, TutoringMessage, TutoringSession
from apollo.stages.exam.message import accept_exam_message
from apollo.stages.tests import factories
from database.models import Course

pytestmark = pytest.mark.integration

# Long enough for an unblocked statement to finish on the test container.
_BLOCKED_AFTER_S = 0.5

_Maker = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _seed_exam(maker: _Maker, slug_prefix: str) -> int:
    async with maker() as db:
        course = Course(name="Exam race", slug=f"{slug_prefix}-exam", subject_name="Physics")
        db.add(course)
        await db.flush()
        concept = await factories.make_concept(db, int(course.id))
        problem = await factories.make_problem(db, concept)
        session = await factories.make_session(
            db, user_id=str(uuid.uuid4()), course_id=int(course.id), concept_id=int(concept.id)
        )
        attempt = await factories.make_attempt(db, session, problem)
        await factories.make_stage_row(db, attempt, 5)
        await db.commit()
        return int(session.id)


async def _send(maker: _Maker, session_id: int, message: str) -> dict[str, Any]:
    async with maker() as db:
        return await accept_exam_message(db, session_id=session_id, message=message)


async def _transcript(maker: _Maker, session_id: int) -> list[tuple[int, str]]:
    async with maker() as db:
        rows: Result[Any] = await db.execute(
            select(TutoringMessage.turn_index, TutoringMessage.content)
            .where(TutoringMessage.session_id == session_id)
            .order_by(TutoringMessage.turn_index)
        )
        return [(int(row.turn_index), str(row.content)) for row in rows]


async def test_concurrent_exam_messages_both_persist(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 22: no accepted message is lost or takes another's place."""
    maker, slug_prefix = pg_committing_sessions
    session_id = await _seed_exam(maker, slug_prefix)

    replies = await asyncio.gather(*(_send(maker, session_id, f"part {n}") for n in range(4)))

    transcript = await _transcript(maker, session_id)
    assert [index for index, _ in transcript] == [0, 1, 2, 3]
    assert sorted(transcript) == sorted(
        (reply["message"]["turn_index"], reply["message"]["content"]) for reply in replies
    )


async def test_exam_message_racing_the_done_claim(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 22: committed before the claim, or refused and not written."""
    maker, slug_prefix = pg_committing_sessions
    session_id = await _seed_exam(maker, slug_prefix)

    async with maker() as holder, maker() as claimer:
        # The message is written but not yet committed when the submit claims.
        written, release = asyncio.Event(), asyncio.Event()
        commit = holder.commit

        async def _held_commit() -> None:
            written.set()
            await release.wait()
            await commit()

        holder.commit = _held_commit  # type: ignore[method-assign]
        sending = asyncio.create_task(
            accept_exam_message(holder, session_id=session_id, message="before the claim")
        )
        await asyncio.wait_for(written.wait(), timeout=10)
        claiming = asyncio.create_task(_claim_grading_slot(claimer, session_id=session_id))
        done, _ = await asyncio.wait({claiming}, timeout=_BLOCKED_AFTER_S)
        assert not done, "the claim did not wait for the message"
        release.set()
        assert await claiming is True
        await sending

    assert await _transcript(maker, session_id) == [(0, "before the claim")]

    other_id = await _seed_exam(maker, f"{slug_prefix}-second")
    async with maker() as claimer:
        # The claim is written but not yet committed when the message arrives.
        await claimer.execute(
            update(TutoringSession)
            .where(TutoringSession.id == other_id)
            .values(phase=SessionPhase.SOLVING.value)
        )
        refused = asyncio.create_task(_send(maker, other_id, "after the claim"))
        finished, _ = await asyncio.wait({refused}, timeout=_BLOCKED_AFTER_S)
        assert not finished, "the message did not wait for the claim"
        await claimer.commit()
        with pytest.raises(SessionFrozenError):
            await refused

    assert await _transcript(maker, other_id) == []
