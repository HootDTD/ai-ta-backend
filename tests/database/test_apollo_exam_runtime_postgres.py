"""The Exam's two writes on the migrated schema, as ``app_runtime`` under RLS.

``create_all`` has no policies or grants, so only the real migration chain shows
that the owner's message and report land and another student's do not.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import ScalarResult, select, text
from sqlalchemy.exc import DBAPIError, NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import TutoringMessage, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.exam.message import accept_exam_message
from apollo.stages.exam.submit import _store_report
from apollo.stages.tests import factories
from database.session import _build_engine
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_OWNER = "00000000-0000-4000-8000-0000000000d1"
_OTHER = "00000000-0000-4000-8000-0000000000d2"
_REPORT = {"topics": [{"name": "Continuity"}]}
_STUDENT_TEXT = "SECRET student words"


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


@dataclass(frozen=True)
class _Exam:
    session: TutoringSession
    session_id: int
    attempt_id: int


async def _seed(db: AsyncSession) -> _Exam:
    """The owner's open Exam, and a second student in the same course."""
    course = await factories.make_course(db)
    for user_id in (_OWNER, _OTHER):
        await _stages_runtime_db.add_user(db, user_id, int(course.id), "student")
    concept = await factories.make_concept(db, int(course.id))
    problem = await factories.make_problem(db, concept)
    session = await factories.make_session(
        db, user_id=_OWNER, course_id=int(course.id), concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, 5)
    return _Exam(session, int(session.id), int(attempt.id))


async def _messages(db: AsyncSession, exam: _Exam) -> list[str]:
    await _stages_runtime_db.as_owner(db)
    found: ScalarResult[Any] = await db.scalars(
        select(TutoringMessage.content).where(TutoringMessage.session_id == exam.session_id)
    )
    return [str(content) for content in found]


async def _report(db: AsyncSession, exam: _Exam) -> object:
    await _stages_runtime_db.as_owner(db)
    return await db.scalar(
        select(StageAttempt.report).where(StageAttempt.attempt_id == exam.attempt_id)
    )


async def test_app_runtime_can_write_an_exam_message(migrated_stages_db: str) -> None:
    """Rule 23: the owning student's message transaction works under RLS."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        exam = await _seed(db)
        await _stages_runtime_db.as_runtime(db, _OWNER)

        reply = await accept_exam_message(db, session_id=exam.session_id, message="my answer")

        assert reply["message"]["turn_index"] == 0
        assert await _messages(db, exam) == ["my answer"]


async def test_app_runtime_can_store_the_exam_report(migrated_stages_db: str) -> None:
    """The column grant and the UPDATE policy let the owner's report land."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        exam = await _seed(db)
        await _stages_runtime_db.as_runtime(db, _OWNER)

        await _store_report(db, attempt_id=exam.attempt_id, payload=_REPORT)

        assert await _report(db, exam) == _REPORT


async def test_another_student_can_do_neither(
    migrated_stages_db: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Rule 23: row security, not only the route, keeps another student out."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        exam = await _seed(db)
        await _stages_runtime_db.as_runtime(db, _OTHER)

        # The session row is hidden, so the transaction stops at its lock.
        with pytest.raises(NoResultFound):
            await accept_exam_message(db, session_id=exam.session_id, message="not mine")
        with caplog.at_level(logging.ERROR):
            await _store_report(db, attempt_id=exam.attempt_id, payload=_REPORT)
        # _store_report swallows errors: none means the UPDATE ran and matched no row.
        assert "apollo_exam_report_not_stored" not in caplog.text
        # The INSERT is refused on its own too, not only because the lock found nothing.
        with pytest.raises(DBAPIError, match="row-level security"):
            await factories.make_message(db, exam.session, attempt_id=exam.attempt_id)
        await db.rollback()

        assert await _messages(db, exam) == []
        assert await _report(db, exam) is None


@pytest.mark.parametrize("character", ["\x00", "\ud800"], ids=["nul", "unpaired_surrogate"])
async def test_a_character_postgres_cannot_store_is_dropped_from_the_message(
    migrated_stages_db: str, character: str
) -> None:
    """A pasted answer is stored, not answered with a server error."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        exam = await _seed(db)
        await _stages_runtime_db.as_runtime(db, _OWNER)

        reply = await accept_exam_message(
            db, session_id=exam.session_id, message=f"F = {character}ma"
        )

        assert reply["message"]["content"] == "F = ma"
        assert await _messages(db, exam) == ["F = ma"]


async def test_failed_exam_writes_leave_no_student_text_in_the_log(
    migrated_stages_db: str,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Student text is never logged, not even as a failed statement's bound value."""
    monkeypatch.setenv("SUPABASE_DB_URL", migrated_stages_db)
    async with _stages_runtime_db.stages_session(migrated_stages_db, _build_engine()) as db:
        exam = await _seed(db)
        # Rolled back with everything else when the session closes.
        await db.execute(text("REVOKE UPDATE (report) ON app.stage_attempts FROM app_runtime"))
        for statement in (
            "CREATE FUNCTION app.refuse_insert() RETURNS trigger LANGUAGE plpgsql "
            "AS $$ BEGIN RAISE EXCEPTION 'insert refused'; END $$",
            "CREATE TRIGGER refuse_insert BEFORE INSERT ON app.tutoring_messages "
            "FOR EACH ROW EXECUTE FUNCTION app.refuse_insert()",
        ):
            await db.execute(text(statement))
        await _stages_runtime_db.as_runtime(db, _OWNER)

        with caplog.at_level(logging.INFO):
            await _store_report(
                db, attempt_id=exam.attempt_id, payload={"feedback": {"headline": _STUDENT_TEXT}}
            )
            with pytest.raises(DBAPIError, match="insert refused") as failed:
                await accept_exam_message(db, session_id=exam.session_id, message=_STUDENT_TEXT)
            # What uvicorn does with an exception no handler claims.
            logging.getLogger(__name__).error("unhandled", exc_info=failed.value)

    assert "apollo_exam_report_not_stored" in caplog.text
    assert "unhandled" in caplog.text
    assert _STUDENT_TEXT not in caplog.text
