"""``handle_exam_done``: what a submit refuses, grades, keeps and replays."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.errors import EmptyAttemptError
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    ProblemAlreadyPracticedError,
    ProblemWithdrawnError,
    SessionClosedError,
    StageError,
)
from apollo.stages.exam import submit
from apollo.stages.guards import load_stage_context
from apollo.stages.tests import factories

_REPORT: dict[str, Any] = {
    "topics": [{"name": "continuity", "status": "covered"}],
    "feedback": {"headline": "Most of it landed."},
}
_GRADE: dict[str, Any] = {"rubric": {"overall": {"score": 80}}, "xp_earned": 12}
_REPLAY: dict[str, Any] = {"rubric": {"overall": {"score": 80}}, "already_graded": True}


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest.fixture
def grader(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    """``handle_done`` as ``submit`` sees it; a first grade with a full report."""
    spy = AsyncMock(return_value={**_GRADE, **_REPORT})
    monkeypatch.setattr(submit, "handle_done", spy)
    return spy


@dataclass(frozen=True)
class _Exam:
    session_id: int
    attempt_id: int


async def _exam(
    db: AsyncSession,
    *,
    result: str | None = None,
    status: str = "active",
    withdrawn: bool = False,
    practised: bool = False,
    report: dict[str, Any] | None = None,
) -> _Exam:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept, quarantined=withdrawn)

    async def _session(session_status: str) -> Any:
        return await factories.make_session(
            db,
            user_id=TEST_USER_ID,
            course_id=TEST_SPACE_ID,
            concept_id=int(concept.id),
            status=session_status,
        )

    if practised:
        walkthrough = await factories.make_attempt(db, await _session("ended"), problem)
        await factories.make_stage_row(db, walkthrough, 1, opened=True)
    session = await _session(status)
    attempt = await factories.make_attempt(db, session, problem, result=result)
    await factories.make_stage_row(db, attempt, 5, report=report)
    await db.commit()
    return _Exam(int(session.id), int(attempt.id))


async def _submit(db: AsyncSession, exam: _Exam) -> dict[str, Any]:
    ctx = await load_stage_context(db, session_id=exam.session_id)
    return await submit.handle_exam_done(
        db, neo=None, session_id=exam.session_id, user_id=TEST_USER_ID, ctx=ctx
    )


async def _stored_report(db: AsyncSession, exam: _Exam) -> dict[str, Any] | None:
    return await db.scalar(
        select(StageAttempt.report).where(StageAttempt.attempt_id == exam.attempt_id)
    )


async def test_exam_submit_after_practice_is_refused(db: AsyncSession, grader: AsyncMock) -> None:
    """Rule 16: a problem Hoot walked the student through is not examined."""
    exam = await _exam(db, practised=True)

    with pytest.raises(ProblemAlreadyPracticedError) as refused:
        await _submit(db, exam)

    assert (refused.value.status_code, refused.value.error_code) == (
        409,
        "problem_already_practiced",
    )
    grader.assert_not_awaited()


async def test_exam_submit_on_an_ended_session_is_session_closed(
    db: AsyncSession, grader: AsyncMock
) -> None:
    exam = await _exam(db, status="ended")

    with pytest.raises(SessionClosedError):
        await _submit(db, exam)

    grader.assert_not_awaited()


async def test_exam_submit_on_a_withdrawn_problem_is_refused(
    db: AsyncSession, grader: AsyncMock
) -> None:
    exam = await _exam(db, withdrawn=True)

    with pytest.raises(ProblemWithdrawnError):
        await _submit(db, exam)

    grader.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "withdrawn", "expected"),
    [
        ("ended", True, SessionClosedError),
        ("active", True, ProblemWithdrawnError),
        ("active", False, ProblemAlreadyPracticedError),
    ],
)
async def test_exam_submit_refusal_order(
    db: AsyncSession,
    grader: AsyncMock,
    status: str,
    withdrawn: bool,
    expected: type[StageError],
) -> None:
    """Closed, then withdrawn, then practised, when all of them hold."""
    exam = await _exam(db, status=status, withdrawn=withdrawn, practised=True)

    with pytest.raises(expected):
        await _submit(db, exam)

    grader.assert_not_awaited()


@pytest.mark.parametrize(
    ("status", "withdrawn", "practised"),
    [("ended", False, False), ("active", False, True), ("ended", True, True)],
    ids=["ended", "practised", "withdrawn_ended_and_practised"],
)
async def test_graded_exam_replays_even_when_practised_withdrawn_or_ended(
    db: AsyncSession,
    grader: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    status: str,
    withdrawn: bool,
    practised: bool,
) -> None:
    """A grade already given is never taken back."""
    grader.return_value = dict(_REPLAY)
    # A withdrawn problem is not in the pool handle_done looks it up in.
    pulled = AsyncMock(return_value=dict(_REPLAY))
    monkeypatch.setattr(submit, "replay_stored_grade", pulled)
    exam = await _exam(
        db,
        result="graded",
        status=status,
        withdrawn=withdrawn,
        practised=practised,
        report=_REPORT,
    )

    assert await _submit(db, exam) == {**_REPLAY, **_REPORT}

    if withdrawn:
        pulled.assert_awaited_once_with(db, session_id=exam.session_id, attempt_id=exam.attempt_id)
        grader.assert_not_awaited()
    else:
        grader.assert_awaited_once()
        pulled.assert_not_awaited()


async def test_empty_exam_submit_uses_the_exam_message(db: AsyncSession, grader: AsyncMock) -> None:
    exam = await _exam(db)
    grader.side_effect = EmptyAttemptError(session_id=exam.session_id, attempt_id=exam.attempt_id)

    with pytest.raises(StageError) as refused:
        await _submit(db, exam)

    assert (refused.value.status_code, refused.value.error_code) == (409, "empty_attempt")
    assert refused.value.message == (
        "There's nothing to grade yet. Write your explanation first, then submit."
    )


async def test_submit_calls_handle_done_with_stage_5(db: AsyncSession, grader: AsyncMock) -> None:
    exam = await _exam(db)

    await _submit(db, exam)

    grader.assert_awaited_once_with(db=db, neo=None, session_id=exam.session_id, stage=5)


async def test_first_grade_stores_only_topics_and_feedback(
    db: AsyncSession, grader: AsyncMock
) -> None:
    exam = await _exam(db)

    assert await _submit(db, exam) == {**_GRADE, **_REPORT}

    await db.rollback()  # what is left is what was committed
    assert await _stored_report(db, exam) == _REPORT


async def test_first_grade_without_feedback_stores_topics_only(
    db: AsyncSession, grader: AsyncMock
) -> None:
    grader.return_value = {**_GRADE, "topics": _REPORT["topics"]}
    exam = await _exam(db)

    await _submit(db, exam)

    assert await _stored_report(db, exam) == {"topics": _REPORT["topics"]}


async def test_report_write_failure_still_returns_the_grade(
    db: AsyncSession,
    grader: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The grade is already committed, so the student is not shown an error."""
    exam = await _exam(db)
    monkeypatch.setattr(db, "commit", AsyncMock(side_effect=RuntimeError("connection lost")))

    assert await _submit(db, exam) == {**_GRADE, **_REPORT}

    assert await _stored_report(db, exam) is None
    failed = [r for r in caplog.records if "apollo_exam_report_not_stored" in r.message]
    assert len(failed) == 1
    assert f"attempt_id={exam.attempt_id}" in failed[0].getMessage()


async def test_replay_merges_the_stored_report(db: AsyncSession, grader: AsyncMock) -> None:
    """The replay payload has no topics or feedback of its own; nothing is rewritten."""
    grader.return_value = dict(_REPLAY)
    exam = await _exam(db, result="graded", report=_REPORT)

    assert await _submit(db, exam) == {**_REPLAY, **_REPORT}
    assert await _stored_report(db, exam) == _REPORT


async def test_replay_without_a_stored_report_is_todays_replay(
    db: AsyncSession, grader: AsyncMock
) -> None:
    grader.return_value = dict(_REPLAY)
    exam = await _exam(db, result="graded")

    assert await _submit(db, exam) == _REPLAY
    assert await _stored_report(db, exam) is None


async def test_first_grade_with_nothing_to_keep_writes_no_report(
    db: AsyncSession, grader: AsyncMock
) -> None:
    """The column stays NULL, so a replay is today's replay."""
    grader.return_value = dict(_GRADE)
    exam = await _exam(db)

    assert await _submit(db, exam) == _GRADE
    assert await _stored_report(db, exam) is None
