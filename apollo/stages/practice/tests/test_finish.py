"""Completion, recap and XP (contracts 6.6)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from typing import Any, cast

import pytest
from sqlalchemy import Table, delete, event, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import (
    Problem,
    ProblemAttempt,
    StudentProgress,
    TutoringSession,
)
from apollo.persistence.stage_models import ProblemStepScript, StageAttempt
from apollo.stages import practice
from apollo.stages.practice import finish
from apollo.stages.practice.tests import _seed
from apollo.stages.tests import factories
from database.models import Base

_GRADE_KEYS = {"band", "grade", "letter", "score", "percent", "percentage", "rubric", "overall"}


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(practice, "SERVED_STAGES", (1,))


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[cast(Table, StudentProgress.__table__)]
        )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


def _keys(value: Any) -> Iterator[str]:
    if isinstance(value, dict):
        for key, inner in value.items():
            yield key
            yield from _keys(inner)
    elif isinstance(value, list):
        for item in value:
            yield from _keys(item)


async def _finished(db: AsyncSession, **kwargs: Any) -> tuple[_seed.Seeded, dict[str, Any]]:
    seeded = await _seed.seed(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, **kwargs)
    rev = await _seed.run_to_last_step(db, seeded)
    done = await _seed.finish_problem(db, seeded, rev)
    assert done.recap is not None and done.progress is not None
    return seeded, {**done.recap, "progress": done.progress}


async def test_recap_payload_has_no_grade_keys(db: AsyncSession) -> None:
    """Rule 3: practice shows steps, mistakes, the next stage and XP, never a grade."""
    seeded, recap = await _finished(db)

    assert not _GRADE_KEYS & set(_keys(recap))
    assert set(recap) == {
        "stage",
        "started_stage",
        "steps",
        "mistakes",
        "next",
        "xp_earned",
        "repeat",
        "progress",
    }
    assert [(s["index"], s["outcome"]) for s in recap["steps"]] == [(1, "own"), (2, "own")]
    assert recap["mistakes"] == []
    assert (recap["xp_earned"], recap["repeat"]) == (10, False)
    assert recap["progress"]["xp_after"] == 10


def test_recap_mistakes_are_the_missed_steps_only() -> None:
    """Contracts 6.5 item 4: the usual mistake of each step the student missed."""
    state = _seed.transitions()[2].state
    missed = state.steps[1].model_copy(update={"misses": 1})
    state = state.model_copy(update={"steps": [state.steps[0], missed]})

    recap = finish.build_recap(state, _seed.script(), 1, 1, 10, False, (1, 4))

    assert recap["mistakes"] == [_seed.script().steps[1].usual_mistake]
    assert "progress" not in recap
    assert set(recap["next"]) == {"stage", "reason_code", "reason", "harder"}


@pytest.mark.parametrize(
    ("stage", "difficulty", "repeat", "xp"),
    [(1, "intro", False, 10), (2, "standard", False, 30), (3, "hard", False, 60),
     (3, "standard", True, 11)],
)  # fmt: skip
def test_practice_xp_is_base_by_recorded_stage_times_difficulty(
    stage: int, difficulty: str, repeat: bool, xp: int
) -> None:
    """Contracts 6.6: 10, 20, 30 by stage, times 1, 1.5 or 2, a quarter on a repeat."""
    assert finish.practice_xp(stage, difficulty, repeat) == xp


async def test_repeat_at_the_same_recorded_stage_pays_a_quarter(db: AsyncSession) -> None:
    """Contracts 6.6: a repeat is the same student, problem and recorded stage, completed."""
    first, _ = await _finished(db, difficulty="hard")

    async def _again(stage: int) -> bool:
        return await finish.is_repeat(
            db,
            user_id=first.user_id,
            problem_id=first.problem_id,
            stage=stage,
            attempt_id=first.attempt_id + 1,
        )

    assert await _again(1) is True
    assert await _again(2) is False
    assert not await finish.is_repeat(
        db,
        user_id=first.user_id,
        problem_id=first.problem_id,
        stage=1,
        attempt_id=first.attempt_id,
    )

    session = await db.get(TutoringSession, first.session_id)
    assert session is not None
    problem = await db.get(Problem, first.problem_id)
    assert problem is not None
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, 1)
    await db.commit()
    again = _seed.Seeded(
        user_id=first.user_id,
        course_id=first.course_id,
        concept_id=first.concept_id,
        session_id=first.session_id,
        attempt_id=int(attempt.id),
        problem_id=first.problem_id,
    )

    done = await _seed.finish_problem(db, again, await _seed.run_to_last_step(db, again))

    assert done.recap is not None
    assert (done.recap["xp_earned"], done.recap["repeat"]) == (5, True)  # 10 * 2.0 * 0.25


async def test_practice_finish_writes_no_grade_surface(db: AsyncSession) -> None:
    """Rule 15: no result, no diagnostic report, no grading or learner-model row."""
    written: set[str] = set()

    def _record(conn: Any, cursor: Any, statement: str, *_: Any) -> None:
        words = statement.replace("main.", "").split()
        if words[0] in ("INSERT", "DELETE"):
            written.add(words[2])
        elif words[0] == "UPDATE":
            written.add(words[1])

    seeded = await _seed.seed(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)
    event.listen(db.get_bind(), "before_cursor_execute", _record)
    rev = await _seed.run_to_last_step(db, seeded)
    await _seed.finish_problem(db, seeded, rev)

    assert written == {
        "stage_attempts",
        "tutoring_messages",
        "student_progress",
        "learning_activities",
    }
    attempt = await db.get(ProblemAttempt, seeded.attempt_id)
    assert attempt is not None
    assert [attempt.result, attempt.diagnostic_report] == [None, None]
    phase = await db.scalar(
        select(TutoringSession.phase).where(TutoringSession.id == seeded.session_id)
    )
    assert phase == "REPORT"
    assert (
        await db.scalar(
            select(StageAttempt.xp_awarded).where(StageAttempt.attempt_id == seeded.attempt_id)
        )
        == 10
    )


async def test_next_ready_is_recomputed_when_served(db: AsyncSession) -> None:
    """Contracts 6.6: readiness is today's, never the one at completion."""
    seeded, recap = await _finished(db)
    stored = {k: v for k, v in recap.items() if k != "progress"}

    async def _serve() -> dict[str, Any]:
        served = await finish.serve_recap(
            db,
            stored,
            user_id=seeded.user_id,
            course_id=seeded.course_id,
            concept_id=seeded.concept_id,
            difficulty="intro",
            progress=await finish.read_progress(
                db, user_id=seeded.user_id, course_id=seeded.course_id
            ),
        )
        assert served["progress"]["xp_earned"] == 0
        assert served["progress"]["xp_after"] == 10
        return cast("dict[str, Any]", served["next"])

    ready = await _serve()
    assert (ready["ready"], ready["not_ready_reason"]) == (True, None)

    await db.execute(
        delete(ProblemStepScript).where(ProblemStepScript.problem_id == seeded.problem_id)
    )
    gone = await _serve()
    assert (gone["ready"], gone["not_ready_reason"]) == (
        False,
        "Hoot has no steps ready for these problems yet.",
    )
    assert "ready" not in stored["next"]


async def test_read_progress_without_a_row_is_zero_and_writes_nothing(db: AsyncSession) -> None:
    """Contracts 6.6: the snapshot's progress read must not create or commit."""
    progress = await finish.read_progress(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)

    assert (progress["xp_earned"], progress["xp_after"], progress["level_after"]) == (0, 0, 1)
    assert await db.scalar(select(StudentProgress.xp_total)) is None
