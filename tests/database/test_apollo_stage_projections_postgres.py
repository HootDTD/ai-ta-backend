"""Teacher projections and student progress with practice attempts in the tables.

Stages 1 to 3 are practice: nothing a teacher or the progress page reports may
move because of them. Stage 5 (the Exam) counts like Teach Apollo.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.persistence.stage_models  # noqa: F401  (puts the stage tables in create_all)
from apollo.handlers.progress import handle_get_progress_detail
from apollo.persistence.models import Concept, Problem, TutoringSession
from apollo.projections.performance import class_performance
from apollo.stages.model import EXAM, PRACTICE_STAGES, TEACH_APOLLO
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_WEAK = "00000000-0000-4000-8000-0000000000a1"
_STRONG = "00000000-0000-4000-8000-0000000000a2"
_TEACHER = "00000000-0000-4000-8000-0000000000b1"
_STUDENTS = (_WEAK, _STRONG)


@dataclass
class _Class:
    course_id: int
    concept: Concept
    problem: Problem
    sessions: dict[str, TutoringSession]


@pytest.fixture(autouse=True)
def _stages_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _attempt(
    db: AsyncSession,
    session: TutoringSession,
    problem: Problem,
    *,
    score: int | None = None,
    stage: int = TEACH_APOLLO,
    message: str | None = None,
    opened: bool = False,
    completed: bool = False,
) -> None:
    """One attempt, graded when it has a score, with a stage row unless stage 4."""
    attempt = await factories.make_attempt(
        db,
        session,
        problem,
        result=None if score is None else "graded",
        diagnostic_report=None if score is None else factories.graded_report(score),
    )
    if stage != TEACH_APOLLO:
        await factories.make_stage_row(db, attempt, stage, opened=opened, completed=completed)
    if message is not None:
        await factories.make_message(db, session, content=message, attempt_id=int(attempt.id))


async def _teach_apollo_class(db: AsyncSession, *, enrol: bool = False) -> _Class:
    """Two students with a graded and an unfinished Teach Apollo attempt each.
    ``enrol`` adds the users and memberships the migrated database needs."""
    course = await factories.make_course(db)
    course_id = int(course.id)
    if enrol:
        for user_id in _STUDENTS:
            await _stages_runtime_db.add_user(db, user_id, course_id, "student")
        await _stages_runtime_db.add_user(db, _TEACHER, course_id, "teacher")
    concept = await factories.make_concept(db, course_id)
    problem = await factories.make_problem(db, concept)
    unfinished = await factories.make_problem(db, concept, "p02")
    sessions = {}
    # The weak score is a give-up until a later attempt exists on the same problem.
    for user_id, score in ((_WEAK, 20), (_STRONG, 90)):
        session = await factories.make_session(
            db, user_id=user_id, course_id=course_id, concept_id=int(concept.id)
        )
        await _attempt(db, session, unfinished, message="force is mass times acceleration")
        await _attempt(db, session, problem, score=score, message="momentum is conserved here")
        sessions[user_id] = session
    return _Class(course_id, concept, problem, sessions)


async def _add_practice(db: AsyncSession, cls: _Class) -> None:
    """Practice by both students: every stage, opened, finished and unopened, on
    the graded problem and on one in a concept Teach Apollo never touched."""
    other = await factories.make_concept(db, cls.course_id)
    elsewhere = await factories.make_problem(db, other)
    for session in cls.sessions.values():
        for stage in PRACTICE_STAGES:
            for problem in (cls.problem, elsewhere):
                for opened, completed in ((True, False), (False, True), (False, False)):
                    await _attempt(
                        db,
                        session,
                        problem,
                        stage=stage,
                        message="yes",
                        opened=opened,
                        completed=completed,
                    )


async def _payload(db: AsyncSession, course_id: int) -> dict[str, Any]:
    return await class_performance(db, search_space_id=course_id)


def _student(payload: dict[str, Any], user_id: str) -> dict[str, Any]:
    return next(s for s in payload["students"] if s["user_id"] == user_id)


async def test_teacher_performance_unchanged_by_practice(db_session: AsyncSession) -> None:
    cls = await _teach_apollo_class(db_session)
    before = await _payload(db_session, cls.course_id)
    assert before["totals"]["attempts"] == 4
    assert "gave_up" in _student(before, _WEAK)["flags"]

    await _add_practice(db_session, cls)

    assert await _payload(db_session, cls.course_id) == before


async def test_practice_stays_excluded_when_course_list_is_emptied(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    cls = await _teach_apollo_class(db_session)
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(cls.course_id))
    before = await _payload(db_session, cls.course_id)
    await _add_practice(db_session, cls)

    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "")

    assert await _payload(db_session, cls.course_id) == before


async def test_exam_attempts_count_like_teach_apollo(db_session: AsyncSession) -> None:
    cls = await _teach_apollo_class(db_session)
    exam_problem = await factories.make_problem(db_session, cls.concept, "p03")
    before = await _payload(db_session, cls.course_id)

    await _attempt(
        db_session,
        cls.sessions[_STRONG],
        exam_problem,
        score=70,
        stage=EXAM,
        message="energy is conserved",
    )

    after = await _payload(db_session, cls.course_id)
    assert after["totals"]["attempts"] == before["totals"]["attempts"] + 1
    assert after["totals"]["graded"] == before["totals"]["graded"] + 1
    assert after["concepts"][0]["attempts"] == before["concepts"][0]["attempts"] + 1
    assert sum(d["graded"] for d in after["activity_by_day"]) == 3
    student = _student(after, _STRONG)
    assert student["problems_tried"] == 3
    assert student["avg_best"] == 80.0
    assert student["engagement"]["teaching_turns"] == 3


async def test_message_without_attempt_id_still_counts(db_session: AsyncSession) -> None:
    cls = await _teach_apollo_class(db_session)

    await factories.make_message(db_session, cls.sessions[_WEAK], content="one more thought")

    payload = await _payload(db_session, cls.course_id)
    assert _student(payload, _WEAK)["engagement"]["teaching_turns"] == 3


async def test_filter_works_for_a_teacher_as_app_runtime(migrated_stages_db: str) -> None:
    """Without the teacher's SELECT policy on the stage rows, NOT EXISTS would
    silently keep every practice attempt."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        cls = await _teach_apollo_class(db, enrol=True)
        await _stages_runtime_db.as_runtime(db, _TEACHER)
        before = await _payload(db, cls.course_id)
        assert before["totals"]["attempts"] == 4

        await _stages_runtime_db.as_owner(db)
        await _add_practice(db, cls)
        await _stages_runtime_db.as_runtime(db, _TEACHER)

        assert await _payload(db, cls.course_id) == before


async def test_practice_never_appears_in_student_progress(db_session: AsyncSession) -> None:
    """``apollo/handlers/progress.py`` lists graded attempts only."""
    cls = await _teach_apollo_class(db_session)

    async def _progress() -> dict[str, Any]:
        return await handle_get_progress_detail(
            db=db_session, user_id=_WEAK, search_space_id=cls.course_id
        )

    before = await _progress()
    assert len(before["detail"]["recent_attempts"]) == 1
    await _add_practice(db_session, cls)

    assert await _progress() == before
