"""An Exam's grade and XP on real Postgres: one commit, and its own repeat rule.

Only independent committing connections can show what a failed Done leaves
behind, so ``apply_xp`` and both XP formulas run for real.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apollo.errors import GradingInProgressError, SessionFrozenError
from apollo.handlers.done import handle_done
from apollo.ontology import KGGraph
from apollo.overseer.topic_score import TopicScoreResult
from apollo.overseer.xp import compute_exam_xp, compute_xp_earned
from apollo.persistence.models import (
    Concept,
    Problem,
    ProblemAttempt,
    SessionPhase,
    StudentProgress,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.exam.message import accept_exam_message
from apollo.stages.exam.submit import handle_exam_done
from apollo.stages.guards import load_stage_context
from apollo.stages.model import EXAM
from apollo.stages.tests import factories
from database.models import Course

pytestmark = pytest.mark.integration

_SCORE = 80
# A verdict for the empty reference graph the patched problem returns.
_NO_IDEAS: dict[str, Any] = {
    "per_step": {},
    "procedure_scores": {},
    "confidences": {},
    "negotiation_counts": {"dual": 0, "disputed": 0, "paraphrased": 0, "skipped": 0},
}
_Maker = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


@dataclass(frozen=True)
class _Student:
    user_id: str
    course_id: int
    concept_id: int
    problem_id: int


async def _seed_student(maker: _Maker, slug_prefix: str) -> _Student:
    async with maker() as db:
        course = Course(name="Exam XP", slug=f"{slug_prefix}-xp", subject_name="Physics")
        db.add(course)
        await db.flush()
        concept = await factories.make_concept(db, int(course.id))
        problem = await factories.make_problem(db, concept)
        await db.commit()
        return _Student(str(uuid.uuid4()), int(course.id), int(concept.id), int(problem.id))


async def _seed_attempt(
    maker: _Maker, student: _Student, *, stage: int | None, result: str | None = None
) -> tuple[int, int]:
    """A session with one attempt and one student message: (session_id, attempt_id)."""
    async with maker() as db:
        concept = await db.get(Concept, student.concept_id)
        problem = await db.get(Problem, student.problem_id)
        assert concept is not None and problem is not None
        # A student has one active session per course: close the earlier one.
        await db.execute(
            update(TutoringSession)
            .where(TutoringSession.user_id == student.user_id)
            .values(status="ended")
        )
        session = await factories.make_session(
            db,
            user_id=student.user_id,
            course_id=student.course_id,
            concept_id=student.concept_id,
        )
        attempt = await factories.make_attempt(db, session, problem, result=result)
        if stage is not None:
            await factories.make_stage_row(db, attempt, stage)
        await factories.make_message(db, session, attempt_id=int(attempt.id))
        await db.commit()
        return int(session.id), int(attempt.id)


@contextmanager
def _grading_patches(student: _Student) -> Iterator[None]:
    """No model or Neo4j call runs; the XP formulas and ``apply_xp`` are real."""
    problem = MagicMock()
    problem.id = "p01"
    problem.database_id = student.problem_id
    problem.problem_text = "text"
    problem.concept_id = "bernoulli_principle"
    problem.reference_solution = []
    problem.to_kg_graph.return_value = KGGraph()
    replaced: dict[str, Any] = {
        "_find_problem": AsyncMock(return_value=problem),
        "KGStore.read_graph": AsyncMock(return_value=KGGraph()),
        "KGStore.stamp_graded_at": AsyncMock(),
        "compute_transcript_coverage_with_spans": AsyncMock(return_value=(_NO_IDEAS, {})),
        "compute_topic_score": MagicMock(
            return_value=TopicScoreResult(_SCORE, "B", _SCORE / 100, 0.0, ())
        ),
        "compute_rubric": MagicMock(return_value={"overall": {"score": 0, "letter": "F"}}),
        "generate_diagnostic": MagicMock(return_value="narrative"),
        "write_artifacts": AsyncMock(return_value=None),
    }
    patchers = [patch(f"apollo.handlers.done.{name}", new=new) for name, new in replaced.items()]
    for patcher in patchers:
        patcher.start()
    try:
        yield
    finally:
        for patcher in reversed(patchers):
            patcher.stop()


async def _done(maker: _Maker, session_id: int, stage: int | None) -> dict[str, Any]:
    async with maker() as db:
        return await handle_done(db=db, neo=MagicMock(), session_id=session_id, stage=stage)


async def _xp_total(maker: _Maker, student: _Student) -> int:
    async with maker() as db:
        total = await db.scalar(
            select(StudentProgress.xp_total).where(
                StudentProgress.user_id == student.user_id,
                StudentProgress.course_id == student.course_id,
            )
        )
        return 0 if total is None else int(total)


async def test_exam_apply_xp_failure_pays_once_on_retry(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 20: an Exam that cannot pay keeps no grade, and the retry pays once."""
    maker, slug_prefix = pg_committing_sessions
    student = await _seed_student(maker, slug_prefix)
    session_id, attempt_id = await _seed_attempt(maker, student, stage=EXAM)
    full = compute_exam_xp(overall_score=_SCORE, difficulty="intro", is_reattempt=False)

    with _grading_patches(student):
        # Raises inside the real apply_xp, after it has added the XP and before
        # it commits.
        with (
            patch(
                "apollo.persistence.progress_repo.level_from_xp",
                side_effect=RuntimeError("progress write failed"),
            ),
            pytest.raises(RuntimeError, match="progress write failed"),
        ):
            await _done(maker, session_id, EXAM)

        async with maker() as db:
            attempt = await db.get(ProblemAttempt, attempt_id)
            session = await db.get(TutoringSession, session_id)
            assert attempt is not None and session is not None
            assert attempt.result is None
            assert not attempt.diagnostic_report
            assert session.phase == SessionPhase.TEACHING.value
        assert await _xp_total(maker, student) == 0

        retry = await _done(maker, session_id, EXAM)
        replay = await _done(maker, session_id, EXAM)

    assert retry["xp_earned"] == full
    assert replay["xp_earned"] == 0
    assert await _xp_total(maker, student) == full
    async with maker() as db:
        attempt = await db.get(ProblemAttempt, attempt_id)
        assert attempt is not None and attempt.result == "graded"


async def test_earlier_exam_does_not_quarter_a_first_teach_attempt(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    maker, slug_prefix = pg_committing_sessions
    student = await _seed_student(maker, slug_prefix)
    await _seed_attempt(maker, student, stage=EXAM, result="graded")
    session_id, _ = await _seed_attempt(maker, student, stage=None)

    with _grading_patches(student):
        out = await _done(maker, session_id, None)

    assert out["xp_earned"] == compute_xp_earned(
        overall_score=_SCORE, difficulty="intro", is_reattempt=False
    )


async def test_second_exam_on_the_same_problem_is_a_repeat_and_an_earlier_teach_attempt_is_not(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    maker, slug_prefix = pg_committing_sessions
    student = await _seed_student(maker, slug_prefix)
    await _seed_attempt(maker, student, stage=None, result="graded")
    first_id, _ = await _seed_attempt(maker, student, stage=EXAM)
    second_id, _ = await _seed_attempt(maker, student, stage=EXAM)

    with _grading_patches(student):
        first = await _done(maker, first_id, EXAM)
        second = await _done(maker, second_id, EXAM)

    for out, is_reattempt in ((first, False), (second, True)):
        assert out["xp_earned"] == compute_exam_xp(
            overall_score=_SCORE, difficulty="intro", is_reattempt=is_reattempt
        )


async def _submit(maker: _Maker, student: _Student, session_id: int) -> dict[str, Any]:
    async with maker() as db:
        ctx = await load_stage_context(db, session_id=session_id)
        return await handle_exam_done(
            db, neo=MagicMock(), session_id=session_id, user_id=student.user_id, ctx=ctx
        )


async def test_double_exam_submit_one_grade_one_award(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 20: two submits at once give one grade, one award and one report."""
    maker, slug_prefix = pg_committing_sessions
    student = await _seed_student(maker, slug_prefix)
    session_id, attempt_id = await _seed_attempt(maker, student, stage=EXAM)
    full = compute_exam_xp(overall_score=_SCORE, difficulty="intro", is_reattempt=False)

    with _grading_patches(student):
        outcomes = await asyncio.gather(
            _submit(maker, student, session_id),
            _submit(maker, student, session_id),
            return_exceptions=True,
        )
        later = await _submit(maker, student, session_id)

    graded = [o for o in outcomes if isinstance(o, dict) and "already_graded" not in o]
    assert len(graded) == 1, outcomes
    other = next(o for o in outcomes if o is not graded[0])
    assert isinstance(other, GradingInProgressError) or (
        isinstance(other, dict) and other["already_graded"] is True and other["xp_earned"] == 0
    ), other
    assert graded[0]["xp_earned"] == full
    assert await _xp_total(maker, student) == full
    async with maker() as db:
        report = await db.scalar(
            select(StageAttempt.report).where(StageAttempt.attempt_id == attempt_id)
        )
    assert report == {"topics": graded[0]["topics"]}
    assert (later["xp_earned"], later["topics"]) == (0, graded[0]["topics"])


async def test_message_after_the_grade_is_refused_and_not_in_the_transcript(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 22: once graded, nothing more can join the answer that was graded."""
    maker, slug_prefix = pg_committing_sessions
    student = await _seed_student(maker, slug_prefix)
    session_id, _ = await _seed_attempt(maker, student, stage=EXAM)

    with _grading_patches(student):
        first = await _submit(maker, student, session_id)
        async with maker() as db:
            with pytest.raises(SessionFrozenError):
                await accept_exam_message(db, session_id=session_id, message="one more thing")
        replay = await _submit(maker, student, session_id)

    async with maker() as db:
        stored = list(
            await db.scalars(
                select(TutoringMessage.content).where(TutoringMessage.session_id == session_id)
            )
        )
    assert "one more thing" not in stored
    assert replay["transcript"] == first["transcript"]
    assert [turn["content"] for turn in replay["transcript"]] == stored
