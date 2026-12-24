"""The wrong-number note on the migrated schema, as ``app_runtime`` under RLS.

``create_all`` has no policies or grants, so only the real migration chain shows
that the script can be read and the note written.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent import structured_llm
from apollo.persistence.models import ProblemAttempt
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import number_note
from apollo.stages.model import EXAM, TEACH_APOLLO
from apollo.stages.tests import factories
from apollo.stages.tests.test_number_note_routes import (
    _ANSWER,
    _NOTE,
    _note_column,
    _Reader,
    _script_json,
)
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_OWNER = "00000000-0000-4000-8000-0000000000f1"


@pytest.fixture(autouse=True)
def _switches_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> _Reader:
    fake = _Reader()
    monkeypatch.setattr(structured_llm, "call_structured", fake)
    return fake


@dataclass(frozen=True)
class _Seeded:
    course_id: int
    attempt_id: int
    problem_id: int


async def _seed(db: AsyncSession, stage: int, monkeypatch: pytest.MonkeyPatch) -> _Seeded:
    """The owner's graded attempt on a problem with a script, then ``app_runtime``."""
    course = await factories.make_course(db)
    await _stages_runtime_db.add_user(db, _OWNER, int(course.id), "student")
    concept = await factories.make_concept(db, int(course.id))
    problem = await factories.make_problem(db, concept)
    script = await factories.make_usable_script(db, problem)
    script.script = _script_json()  # type: ignore[assignment]  # untyped column
    session = await factories.make_session(
        db, user_id=_OWNER, course_id=int(course.id), concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(
        db, session, problem, result="graded", diagnostic_report=factories.graded_report(70)
    )
    if stage == EXAM:
        await factories.make_stage_row(db, attempt, EXAM, report={"topics": []})
    monkeypatch.setenv("APOLLO_REASONING_GRADING_COURSE_IDS", str(course.id))
    seeded = _Seeded(int(course.id), int(attempt.id), int(problem.id))
    await _stages_runtime_db.as_runtime(db, _OWNER)
    return seeded


async def _note(db: AsyncSession, seeded: _Seeded, stage: int) -> dict[str, Any]:
    return await number_note.with_number_note(
        db,
        {"transcript": [{"role": "student", "content": _ANSWER}]},
        stage=stage,
        course_id=seeded.course_id,
        attempt_id=seeded.attempt_id,
        problem_id=seeded.problem_id,
    )


@pytest.mark.parametrize("stage", [TEACH_APOLLO, EXAM])
async def test_runtime_role_reads_the_script_and_stores_the_note(
    migrated_stages_db: str, reader: _Reader, monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        seeded = await _seed(db, stage, monkeypatch)

        payload = await _note(db, seeded, stage)

        assert payload[number_note.NOTE_KEY] == _NOTE
        stored = await _note_column(db, stage, seeded.attempt_id)
        before = {"topics": []} if stage == EXAM else factories.graded_report(70)
        assert stored == {**before, number_note.NOTE_KEY: _NOTE}


async def test_failed_statement_leaves_the_session_usable(
    migrated_stages_db: str, reader: _Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A Postgres error aborts its transaction; the savepoint keeps the caller's."""

    async def _broken(db: AsyncSession, _problem: object) -> None:
        await db.execute(text("SELECT 1 / 0"))

    monkeypatch.setattr(number_note, "load_usable_script", _broken)
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        seeded = await _seed(db, TEACH_APOLLO, monkeypatch)

        payload = await _note(db, seeded, TEACH_APOLLO)

        assert number_note.NOTE_KEY not in payload
        assert reader.calls == 0
        found = await db.scalar(
            select(ProblemAttempt.id).where(ProblemAttempt.id == seeded.attempt_id)
        )
        assert found == seeded.attempt_id
        assert await db.scalar(select(StageAttempt.attempt_id)) is None
