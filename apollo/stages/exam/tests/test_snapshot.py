"""The Exam's snapshot keys: the state, and the report once there is a grade."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import event, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.exam import snapshot
from apollo.stages.tests import factories

_COVERAGE: dict[str, Any] = {"per_step": {"s1": "covered"}}
_GRADE: dict[str, Any] = {
    **factories.graded_report(82),
    "rubric": {"procedure": {"score": 82}},
    "coverage": _COVERAGE,
}
_KEPT: dict[str, Any] = {
    "topics": [{"name": "continuity", "status": "covered"}],
    "feedback": {"headline": "Most of it landed."},
}


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@dataclass
class _Exam:
    session: TutoringSession
    attempt: ProblemAttempt
    stage_row: StageAttempt


async def _exam(
    db: AsyncSession,
    *,
    phase: str = "TEACHING",
    result: str | None = None,
    grade: dict[str, Any] | None = None,
    kept: dict[str, Any] | None = None,
) -> _Exam:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept)
    session = await factories.make_session(
        db,
        user_id=TEST_USER_ID,
        course_id=TEST_SPACE_ID,
        concept_id=int(concept.id),
        phase=phase,
    )
    attempt = await factories.make_attempt(
        db, session, problem, result=result, diagnostic_report=grade
    )
    stage_row = await factories.make_stage_row(db, attempt, 5, report=kept)
    await db.commit()
    return _Exam(session, attempt, stage_row)


async def _build(db: AsyncSession, exam: _Exam) -> dict[str, Any]:
    return await snapshot.build(
        db, session=exam.session, attempt=exam.attempt, stage_row=exam.stage_row, messages=[]
    )


async def _claim(db: AsyncSession, exam: _Exam, *, minutes_ago: int) -> None:
    await db.execute(
        update(TutoringSession)
        .where(TutoringSession.id == exam.session.id)
        .values(phase="SOLVING", updated_at=datetime.now(UTC) - timedelta(minutes=minutes_ago))
    )
    await db.commit()


async def _claimed(db: AsyncSession, *, minutes_ago: int) -> _Exam:
    exam = await _exam(db)
    await _claim(db, exam, minutes_ago=minutes_ago)
    return exam


async def _statements(db: AsyncSession, exam: _Exam) -> int:
    seen: list[str] = []

    def _record(*args: Any) -> None:
        seen.append(args[2])

    engine = db.get_bind()
    event.listen(engine, "before_cursor_execute", _record)
    try:
        await _build(db, exam)
    finally:
        event.remove(engine, "before_cursor_execute", _record)
    return len(seen)


async def test_state_is_writing_before_and_after_a_message(db: AsyncSession) -> None:
    exam = await _exam(db)

    before = await _build(db, exam)
    await factories.make_message(db, exam.session, attempt_id=int(exam.attempt.id))
    await db.commit()

    assert before == await _build(db, exam) == {"exam": {"state": "writing"}}


async def test_state_is_grading_while_the_claim_is_live(db: AsyncSession) -> None:
    exam = await _claimed(db, minutes_ago=14)

    assert await _build(db, exam) == {"exam": {"state": "grading"}}


async def test_stale_claim_reads_as_writing(db: AsyncSession) -> None:
    """A grade that died mid-way must not leave the student unable to submit again."""
    exam = await _claimed(db, minutes_ago=16)

    assert await _build(db, exam) == {"exam": {"state": "writing"}}


async def test_no_extra_query_unless_the_phase_is_solving(db: AsyncSession) -> None:
    exam = await _exam(db)
    assert await _statements(db, exam) == 0

    await _claim(db, exam, minutes_ago=1)
    assert await _statements(db, exam) == 1


async def test_graded_snapshot_has_the_report_at_top_level_with_topics_and_feedback(
    db: AsyncSession,
) -> None:
    exam = await _exam(db, phase="REPORT", result="graded", grade=_GRADE, kept=_KEPT)

    out = await _build(db, exam)

    assert out["exam"] == {"state": "graded"}
    report = out["report"]
    assert report["rubric"]["procedure"] == {"score": 82}
    assert report["rubric"]["overall"]["score"] == 82
    assert report["diagnostic_narrative"] == "Good start."
    assert report["coverage"] == _COVERAGE
    assert (report["topics"], report["feedback"]) == (_KEPT["topics"], _KEPT["feedback"])


async def test_graded_snapshot_without_a_stored_report_has_no_topics_or_feedback(
    db: AsyncSession,
) -> None:
    exam = await _exam(db, phase="REPORT", result="graded", grade=_GRADE)

    report = (await _build(db, exam))["report"]

    assert set(report) == {"rubric", "diagnostic_narrative", "coverage"}


@pytest.mark.parametrize("failure", ["missing", "raises"])
async def test_unreadable_stored_grade_leaves_the_report_out(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    """The snapshot still loads, and the view can ask Done for the replay instead."""
    if failure == "raises":
        monkeypatch.setattr(
            snapshot, "_stored_grade_payload", AsyncMock(side_effect=ValueError("bad report"))
        )
    exam = await _exam(db, phase="REPORT", result="graded", kept=_KEPT)

    assert await _build(db, exam) == {"exam": {"state": "graded"}}


async def test_report_has_only_the_allowed_keys(db: AsyncSession) -> None:
    """Rule 3: nothing beyond the Done payload's report reaches the student; no
    XP, replay flag or stored extra."""
    kept = {**_KEPT, "score": 82, "stage": 5}
    exam = await _exam(db, phase="REPORT", result="graded", grade=_GRADE, kept=kept)

    out = await _build(db, exam)

    assert set(out) == {"exam", "report"}
    assert set(out["report"]) == {
        "rubric",
        "diagnostic_narrative",
        "coverage",
        "topics",
        "feedback",
    }


@pytest.mark.parametrize("phase", ["TEACHING", "SOLVING"])
async def test_no_report_and_no_coverage_before_the_grade(db: AsyncSession, phase: str) -> None:
    exam = await _exam(db, phase=phase, grade=_GRADE, kept=_KEPT)

    assert set(await _build(db, exam)) == {"exam"}
