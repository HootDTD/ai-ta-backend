"""Stage selection on Postgres, as the student under RLS."""

from __future__ import annotations

import pytest

from apollo.stages.errors import ProblemAlreadyPracticedError
from apollo.stages.selection import load_stage_pool, select_for_stage, teach_exclusions
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000b1"


async def test_selection_on_postgres(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        course_id = int(course.id)
        monkeypatch.setenv("APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS", str(course_id))
        await _stages_runtime_db.add_user(db, _STUDENT, course_id, "student")
        concept = await factories.make_concept(db, course_id)
        concept_id = int(concept.id)
        walked = await factories.make_problem(db, concept, "p01")
        written = await factories.make_problem(db, concept, "p02", model_written=True)
        fresh = await factories.make_problem(db, concept, "p03")
        for problem in (walked, written):
            await factories.make_usable_script(db, problem)
        session = await factories.make_session(
            db, user_id=_STUDENT, course_id=course_id, concept_id=concept_id, status="ended"
        )
        attempt = await factories.make_attempt(db, session, walked)
        await factories.make_stage_row(db, attempt, 1, opened=True)

        await _stages_runtime_db.as_runtime(db, _STUDENT)

        pool = await load_stage_pool(
            db, user_id=_STUDENT, course_id=course_id, concept_id=concept_id
        )
        assert [p.id for p in pool.offered(1)] == ["p01", "p02"]
        assert [p.id for p in pool.offered(4)] == ["p03"]
        assert await teach_exclusions(
            db, user_id=_STUDENT, course_id=course_id, concept_id=concept_id
        ) == sorted([int(walked.id), int(written.id)])
        chosen = await select_for_stage(
            db,
            user_id=_STUDENT,
            course_id=course_id,
            concept_id=concept_id,
            stage=5,
            problem_code="p03",
        )
        assert chosen.database_id == fresh.id
        with pytest.raises(ProblemAlreadyPracticedError):
            await select_for_stage(
                db,
                user_id=_STUDENT,
                course_id=course_id,
                concept_id=concept_id,
                stage=5,
                problem_code="p01",
            )
