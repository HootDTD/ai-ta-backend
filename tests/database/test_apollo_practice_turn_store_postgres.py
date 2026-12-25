"""Practice turns against each other on real Postgres (contracts 6.4, 6.6).

SQLite ignores row locks, so only independent committing connections show that
XP is paid once and that no two messages take the same place.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Result, ScalarResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.persistence.stage_models  # noqa: F401 - registers the tables before create_all
from apollo.persistence.models import StudentProgress, TutoringMessage, TutoringSession
from apollo.persistence.progress_repo import apply_xp
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    PracticeFinishedError,
    PracticeTurnConflictError,
    PracticeTurnInProgressError,
    SessionClosedError,
)
from apollo.stages.guards import StageContext
from apollo.stages.practice import turn_store
from apollo.stages.practice.tests import _seed
from apollo.stages.tests import factories
from database.models import Course

pytestmark = pytest.mark.integration

_Maker = async_sessionmaker[AsyncSession]
_LOST = (PracticeTurnInProgressError, PracticeTurnConflictError, PracticeFinishedError)


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _seed_practice(maker: _Maker, slug_prefix: str, **kwargs: Any) -> _seed.Seeded:
    async with maker() as db:
        course = Course(name="Practice race", slug=f"{slug_prefix}-practice", subject_name="Fluids")
        db.add(course)
        await db.flush()
        return await _seed.seed(db, user_id=str(uuid.uuid4()), course_id=int(course.id), **kwargs)


async def _replies_and_indices(maker: _Maker, session_id: int) -> tuple[int, list[int]]:
    async with maker() as db:
        result: Result[Any] = await db.execute(
            select(TutoringMessage.role, TutoringMessage.turn_index)
            .where(TutoringMessage.session_id == session_id)
            .order_by(TutoringMessage.turn_index)
        )
        rows = result.all()
    return sum(r.role == "apollo" for r in rows), [int(r.turn_index) for r in rows]


async def _outcome(maker: _Maker, seeded: _seed.Seeded) -> tuple[Any, ...]:
    """(completion marker set, XP recorded, XP total, Hoot's replies)."""
    async with maker() as db:
        marker: Result[Any] = await db.execute(
            select(StageAttempt.practice_completed_at, StageAttempt.xp_awarded).where(
                StageAttempt.attempt_id == seeded.attempt_id
            )
        )
        row = marker.one()
        total = await db.scalar(
            select(StudentProgress.xp_total).where(StudentProgress.user_id == seeded.user_id)
        )
    replies, _ = await _replies_and_indices(maker, seeded.session_id)
    return row.practice_completed_at is not None, row.xp_awarded, total, replies


async def _at_last_step(maker: _Maker, slug_prefix: str) -> tuple[_seed.Seeded, int]:
    seeded = await _seed_practice(maker, slug_prefix)
    async with maker() as db:
        return seeded, await _seed.run_to_last_step(db, seeded)


async def test_session_ended_after_the_guard_is_refused_with_nothing_written(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """A session that ends between the guard and the claim refuses the turn."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_practice(maker, slug_prefix, opened=True)

    async with maker() as db:
        context = await _seed.context(db, seeded)
        async with maker() as other:
            await other.execute(
                update(TutoringSession)
                .where(TutoringSession.id == seeded.session_id)
                .values(status="ended")
            )
            await other.commit()
        with pytest.raises(SessionClosedError):
            await turn_store.accept_turn(
                db, context=context, action="answer", message="4 m/s", client_rev=0
            )

    assert await _replies_and_indices(maker, seeded.session_id) == (0, [])
    async with maker() as db:
        claim: Result[Any] = await db.execute(
            select(StageAttempt.practice_rev, StageAttempt.turn_claimed_at).where(
                StageAttempt.attempt_id == seeded.attempt_id
            )
        )
        assert tuple(claim.one()) == (0, None)


async def test_three_concurrent_finishing_turns_award_once(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 20: three clicks on the final answer pay once and store one reply."""
    maker, slug_prefix = pg_committing_sessions
    seeded, rev = await _at_last_step(maker, slug_prefix)

    async def _click() -> turn_store.FinishedTurn:
        async with maker() as db:
            return await _seed.finish_problem(db, seeded, rev)

    results = await asyncio.gather(_click(), _click(), _click(), return_exceptions=True)

    won = [r for r in results if isinstance(r, turn_store.FinishedTurn)]
    assert len(won) == 1
    assert all(isinstance(r, _LOST) for r in results if r is not won[0])
    assert await _outcome(maker, seeded) == (True, 10, 10, 3)


async def test_three_finishes_of_one_claim_award_once(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 20: the finishing UPDATE itself lets only one transaction complete."""
    maker, slug_prefix = pg_committing_sessions
    seeded, rev = await _at_last_step(maker, slug_prefix)
    async with maker() as db:
        accepted = await _seed.accept(db, seeded, "answer", rev, _seed.ANSWERS[1])

    async def _finish() -> turn_store.FinishedTurn:
        async with maker() as db:
            return await _seed.finish(db, seeded, accepted, _seed.transitions()[2])

    results = await asyncio.gather(_finish(), _finish(), _finish(), return_exceptions=True)

    assert sorted(type(r).__name__ for r in results) == [
        "FinishedTurn",
        "PracticeTurnConflictError",
        "PracticeTurnConflictError",
    ]
    assert await _outcome(maker, seeded) == (True, 10, 10, 3)


async def test_completion_with_apply_xp_failing_pays_once_on_retry(
    pg_committing_sessions: tuple[_Maker, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 20: marker, reply and XP land together or not at all."""
    maker, slug_prefix = pg_committing_sessions
    seeded, rev = await _at_last_step(maker, slug_prefix)

    async def _awards_then_dies(**kwargs: Any) -> dict[str, Any]:
        await apply_xp(**kwargs)
        raise RuntimeError("died after the award")

    async with maker() as db:
        accepted = await _seed.accept(db, seeded, "answer", rev, _seed.ANSWERS[1])
        with monkeypatch.context() as broken:
            broken.setattr(turn_store, "apply_xp", _awards_then_dies)
            with pytest.raises(RuntimeError):
                await _seed.finish(db, seeded, accepted, _seed.transitions()[2])
        await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=accepted.token)
    assert await _outcome(maker, seeded) == (False, None, None, 2)

    async with maker() as db:
        retried = await _seed.accept(db, seeded, "retry", accepted.token + 1)
        await _seed.finish(db, seeded, retried, _seed.transitions()[2])

    assert await _outcome(maker, seeded) == (True, 10, 10, 3)


async def test_concurrent_sends_and_replies_have_unique_contiguous_indices(
    pg_committing_sessions: tuple[_Maker, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 22: writers of one session that pick the same index all get a place."""
    maker, slug_prefix = pg_committing_sessions
    first = await _seed_practice(maker, slug_prefix, opened=True)
    attempts = [first]
    async with maker() as db:
        session = await db.get(TutoringSession, first.session_id)
        assert session is not None
        concept = await factories.make_concept(db, first.course_id)
        for code in ("p02", "p03"):
            problem = await factories.make_problem(db, concept, code)
            attempt = await factories.make_attempt(db, session, problem)
            await factories.make_stage_row(db, attempt, 1, opened=True)
            attempts.append(
                _seed.Seeded(
                    user_id=first.user_id,
                    course_id=first.course_id,
                    concept_id=int(concept.id),
                    session_id=first.session_id,
                    attempt_id=int(attempt.id),
                    problem_id=int(problem.id),
                )
            )
        await db.commit()

    next_index = turn_store._next_turn_index
    together = asyncio.Barrier(len(attempts))
    picked: list[int] = []

    async def _first_picks_agree(db: AsyncSession, session_id: int) -> int:
        index = await next_index(db, session_id)
        picked.append(index)
        if len(picked) <= len(attempts):
            await together.wait()  # every writer has picked before any inserts
        return index

    monkeypatch.setattr(turn_store, "_next_turn_index", _first_picks_agree)
    async with maker() as db:
        # The current attempt moved on, so each context is built for its own.
        current = await _seed.context(db, first)
    contexts = [
        dataclasses.replace(current, attempt_id=a.attempt_id, problem_id=a.problem_id)
        for a in attempts
    ]

    async def _send(context: StageContext) -> turn_store.AcceptedTurn:
        async with maker() as db:
            return await turn_store.accept_turn(
                db, context=context, action="answer", message="4 m/s", client_rev=0
            )

    async def _reply(context: StageContext, accepted: turn_store.AcceptedTurn) -> None:
        async with maker() as db:
            await turn_store.finish_turn(
                db,
                accepted=accepted,
                context=context,
                state=_seed.transitions()[1].state,
                stage=1,
                reply=_seed.reply("Good.", "answer"),
            )

    accepted = await asyncio.gather(*(_send(context) for context in contexts))
    assert picked[:3] == [0, 0, 0]
    picked.clear()
    await asyncio.gather(*map(_reply, contexts, accepted))

    assert picked[:3] == [3, 3, 3]
    assert await _replies_and_indices(maker, first.session_id) == (3, list(range(6)))


async def test_stale_claim_is_reclaimed_and_the_old_owner_writes_nothing(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """A stale turn cannot overwrite a newer one."""
    maker, slug_prefix = pg_committing_sessions
    seeded, rev = await _at_last_step(maker, slug_prefix)

    async with maker() as old_db, maker() as new_db:
        old = await _seed.accept(old_db, seeded, "answer", rev, "193000 Pa")
        await new_db.execute(
            update(StageAttempt)
            .where(StageAttempt.attempt_id == seeded.attempt_id)
            .values(turn_claimed_at=datetime.now(UTC) - timedelta(seconds=91))
        )
        await new_db.commit()
        new = await _seed.accept(new_db, seeded, "answer", old.token, _seed.ANSWERS[1])

        with pytest.raises(PracticeTurnConflictError):
            await _seed.finish(old_db, seeded, old, _seed.transitions()[2], "old")
        await turn_store.release_turn(old_db, attempt_id=seeded.attempt_id, token=old.token)
        assert await _outcome(maker, seeded) == (False, None, None, 2)
        await _seed.finish(new_db, seeded, new, _seed.transitions()[2], "new")

    async with maker() as db:
        contents: ScalarResult[str] = await db.scalars(
            select(TutoringMessage.content).where(TutoringMessage.session_id == seeded.session_id)
        )
        stored = list(contents)
    assert "new" in stored and "old" not in stored
    assert await _outcome(maker, seeded) == (True, 10, 10, 3)
