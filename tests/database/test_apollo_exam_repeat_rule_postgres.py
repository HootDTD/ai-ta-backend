"""The Exam repeat rule on the migrated schema, as the student under RLS."""

from __future__ import annotations

from apollo.persistence.attempt_history import has_prior_graded_attempt
from apollo.persistence.models import Problem
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000e1"


async def test_repeat_rule_on_the_real_schema(migrated_stages_db: str) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        course_id = int(course.id)
        await _stages_runtime_db.add_user(db, _STUDENT, course_id, "student")
        concept = await factories.make_concept(db, course_id)
        taught = await factories.make_problem(db, concept, "p01")
        examined = await factories.make_problem(db, concept, "p02")

        async def _graded(problem: Problem, stage: int | None) -> None:
            session = await factories.make_session(
                db, user_id=_STUDENT, course_id=course_id, status="ended"
            )
            attempt = await factories.make_attempt(db, session, problem, result="graded")
            if stage is not None:
                await factories.make_stage_row(db, attempt, stage)

        await _graded(taught, None)
        await _graded(examined, 5)
        await _stages_runtime_db.as_runtime(db, _STUDENT)

        async def _prior(problem: Problem, **which: bool) -> bool:
            return await has_prior_graded_attempt(
                db=db,
                user_id=_STUDENT,
                course_id=course_id,
                problem_id=int(problem.id),
                exclude_attempt_id=0,
                **which,
            )

        assert await _prior(taught) is True
        assert await _prior(taught, exam_only=True) is False
        assert await _prior(taught, exclude_exam=True) is True
        assert await _prior(examined) is True
        assert await _prior(examined, exam_only=True) is True
        assert await _prior(examined, exclude_exam=True) is False
