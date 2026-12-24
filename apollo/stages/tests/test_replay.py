"""A stored grade is replayed for a problem that was pulled after grading."""

from __future__ import annotations

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import StudentProgress
from apollo.stages.errors import ProblemWithdrawnError
from apollo.stages.replay import replay_stored_grade
from apollo.stages.tests import factories
from apollo.stages.tests._off_baseline import _statement_log


@pytest.fixture
async def seeded(
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[AsyncSession, int, int, list[list[object]]]]:
    """A graded attempt on a withdrawn problem, with the given stored report."""
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        concept = await factories.make_concept(db, TEST_SPACE_ID)
        problem = await factories.make_problem(db, concept, quarantined=True)
        session = await factories.make_session(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)
        attempt = await factories.make_attempt(
            db, session, problem, result="graded", diagnostic_report=request.param
        )
        await factories.make_message(db, session, attempt_id=int(attempt.id))
        await db.commit()
        yield db, int(session.id), int(attempt.id), _statement_log(engine)
    await engine.dispose()


@pytest.mark.parametrize("seeded", [factories.graded_report(82)], indirect=True)
async def test_graded_attempt_on_withdrawn_problem_replays_without_writes(
    seeded: tuple[AsyncSession, int, int, list[list[object]]],
) -> None:
    db, session_id, attempt_id, statements = seeded

    payload = await replay_stored_grade(db, session_id=session_id, attempt_id=attempt_id)

    assert payload["already_graded"] is True
    assert payload["rubric"]["overall"]["score"] == 82
    assert payload["xp_earned"] == 0
    assert [turn["content"] for turn in payload["transcript"]] == [
        "force is mass times acceleration"
    ]
    assert {verb for verb, _tables in statements} == {"SELECT"}
    assert not db.new and not db.dirty
    assert await db.scalar(select(func.count()).select_from(StudentProgress)) == 0


@pytest.mark.parametrize("seeded", [None], indirect=True)
async def test_a_grade_with_nothing_stored_is_refused_as_withdrawn(
    seeded: tuple[AsyncSession, int, int, list[list[object]]],
) -> None:
    db, session_id, attempt_id, _statements = seeded

    with pytest.raises(ProblemWithdrawnError):
        await replay_stored_grade(db, session_id=session_id, attempt_id=attempt_id)
