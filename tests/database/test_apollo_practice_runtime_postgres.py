"""The practice turn's writes on the migrated schema, as ``app_runtime`` under RLS.

A missing SELECT policy or column grant shows as a silent zero-row UPDATE, so
only the real migration chain proves the owner's turn lands and no one else's.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Result, ScalarResult, select
from sqlalchemy.exc import NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import StudentProgress, TutoringMessage, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import PracticeFinishedError
from apollo.stages.practice import turn_store
from apollo.stages.practice.tests import _seed
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_OWNER = "00000000-0000-4000-8000-0000000000e1"
_OTHER = "00000000-0000-4000-8000-0000000000e2"


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _seed_two_students(db: AsyncSession) -> _seed.Seeded:
    """The owner's unopened Walkthrough, and a second student in the same course."""
    course = await factories.make_course(db)
    for user_id in (_OWNER, _OTHER):
        await _stages_runtime_db.add_user(db, user_id, int(course.id), "student")
    return await _seed.seed(db, user_id=_OWNER, course_id=int(course.id))


async def _stored(db: AsyncSession, seeded: _seed.Seeded) -> tuple[Any, ...]:
    """Read as the database owner: (stage row, message count, XP, session phase)."""
    await _stages_runtime_db.as_owner(db)
    rows: Result[Any] = await db.execute(
        select(
            StageAttempt.practice_rev,
            StageAttempt.turn_claimed_at,
            StageAttempt.xp_awarded,
        ).where(StageAttempt.attempt_id == seeded.attempt_id)
    )
    messages: ScalarResult[Any] = await db.scalars(
        select(TutoringMessage.id).where(TutoringMessage.session_id == seeded.session_id)
    )
    total = await db.scalar(
        select(StudentProgress.xp_total).where(StudentProgress.user_id == seeded.user_id)
    )
    phase = await db.scalar(
        select(TutoringSession.phase).where(TutoringSession.id == seeded.session_id)
    )
    return tuple(rows.one()), len(messages.all()), total, phase


async def test_helpers_update_one_own_row_and_zero_of_another_student(
    migrated_stages_db: str,
) -> None:
    """Rule 23: claim, finish, completion and release, for the owner and not for another."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        seeded = await _seed_two_students(db)
        opened, first, last = _seed.transitions()
        await _stages_runtime_db.as_runtime(db, _OWNER)
        accepted = await _seed.accept(db, seeded, "open", 0)
        rev = (await _seed.finish(db, seeded, accepted, opened)).rev
        held = await _seed.accept(db, seeded, "answer", rev, _seed.ANSWERS[0])
        context = await _seed.context(db, seeded)
        before = await _stored(db, seeded)

        await _stages_runtime_db.as_runtime(db, _OTHER)
        # The claim matches no row, and the re-read finds none to explain it.
        with pytest.raises(NoResultFound):
            await turn_store.accept_turn(
                db, context=context, action="retry", message=None, client_rev=held.token
            )
        with pytest.raises(NoResultFound):
            await turn_store.finish_turn(
                db,
                accepted=held,
                context=context,
                state=first.state,
                stage=1,
                reply=_seed.reply("not mine", "answer"),
            )
        await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=held.token)
        assert await _stored(db, seeded) == before

        await _stages_runtime_db.as_runtime(db, _OWNER)
        await turn_store.release_turn(db, attempt_id=seeded.attempt_id, token=held.token)
        rev = held.token + 1
        (row, _, _, _) = await _stored(db, seeded)
        assert row == (rev, None, None)

        await _stages_runtime_db.as_runtime(db, _OWNER)
        retried = await _seed.accept(db, seeded, "retry", rev)
        rev = (await _seed.finish(db, seeded, retried, first)).rev
        done = await _seed.finish_problem(db, seeded, rev)
        with pytest.raises(PracticeFinishedError) as refused:
            await _seed.accept(db, seeded, "answer", done.rev, "again")

        # The finished refusal reads the recap, progress and picker pool as the student.
        assert refused.value.recap["progress"]["xp_after"] == 10
        assert await _stored(db, seeded) == ((done.rev, None, 10), 5, 10, "REPORT")
