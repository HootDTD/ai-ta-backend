"""The stage context query on Postgres, read as the student under RLS."""

from __future__ import annotations

from apollo.stages.guards import StageContext, load_stage_context
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000a1"


async def test_context_on_postgres(migrated_stages_db: str) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        await _stages_runtime_db.add_user(db, _STUDENT, int(course.id), "student")
        concept = await factories.make_concept(db, int(course.id))
        problem = await factories.make_problem(db, concept, difficulty="standard")
        pulled = await factories.make_problem(db, concept, "p02", quarantined=True)

        async def _session(status: str) -> int:
            session = await factories.make_session(
                db,
                user_id=_STUDENT,
                course_id=int(course.id),
                concept_id=int(concept.id),
                status=status,
            )
            return int(session.id)

        practice_id = await _session("ended")
        practice = await factories.make_session(
            db, user_id=_STUDENT, course_id=int(course.id), status="ended"
        )
        walked = await factories.make_attempt(db, practice, problem)
        await factories.make_stage_row(db, walked, 1, opened=True)
        live = await factories.make_session(
            db, user_id=_STUDENT, course_id=int(course.id), concept_id=int(concept.id)
        )
        await factories.make_attempt(db, live, pulled)
        current = await factories.make_attempt(db, live, problem)

        await _stages_runtime_db.as_runtime(db, _STUDENT)

        assert await load_stage_context(db, session_id=int(live.id)) == StageContext(
            stage=4,
            attempt_id=int(current.id),
            problem_id=int(problem.id),
            attempt_result=None,
            session_status="active",
            problem_withdrawn=False,
            practised_elsewhere=True,
            course_id=int(course.id),
            concept_id=int(concept.id),
            difficulty="standard",
        )
        assert (await load_stage_context(db, session_id=int(practice.id))).stage == 1
        empty = await load_stage_context(db, session_id=practice_id)
        assert (empty.stage, empty.attempt_id, empty.practised_elsewhere) == (4, None, False)

        await _stages_runtime_db.as_owner(db)
        live.current_problem_id = pulled.id
        await db.flush()
        await _stages_runtime_db.as_runtime(db, _STUDENT)

        assert (await load_stage_context(db, session_id=int(live.id))).problem_withdrawn
