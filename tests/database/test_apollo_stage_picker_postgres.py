"""The picker payload on Postgres, read as the student under RLS."""

from __future__ import annotations

import pytest

from apollo.handlers.browse import handle_list_problems
from apollo.stages import exam, practice
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000a1"
_OTHER = "00000000-0000-4000-8000-0000000000a2"


async def test_picker_on_postgres(migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        course_id = int(course.id)
        for user_id in (_STUDENT, _OTHER):
            await _stages_runtime_db.add_user(db, user_id, course_id, "student")
        concept = await factories.make_concept(db, course_id)
        practised = await factories.make_problem(db, concept, "p01")
        await factories.make_usable_script(db, practised)
        fresh = await factories.make_problem(db, concept, "p02")
        await factories.make_usable_script(db, fresh)

        for user_id, problem in ((_STUDENT, practised), (_OTHER, fresh)):
            session = await factories.make_session(
                db, user_id=user_id, course_id=course_id, concept_id=int(concept.id)
            )
            attempt = await factories.make_attempt(db, session, problem)
            await factories.make_stage_row(db, attempt, 1, opened=True)
            if user_id == _STUDENT:
                mine = int(session.id)

        finished: dict[str, int] = {}
        for user_id in (_STUDENT, _OTHER):
            session = await factories.make_session(
                db,
                user_id=user_id,
                course_id=course_id,
                concept_id=int(concept.id),
                status="ended",
            )
            attempt = await factories.make_attempt(db, session, fresh)
            await factories.make_stage_row(db, attempt, 2, completed=True)
            finished[user_id] = int(session.id)

        # Pinned: later modules serve more stages.
        monkeypatch.setattr(practice, "SERVED_STAGES", ())
        monkeypatch.setattr(exam, "SERVED_STAGES", ())
        monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
        monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(course_id))
        await _stages_runtime_db.as_runtime(db, _STUDENT)

        listing = await handle_list_problems(
            db,
            user_id=_STUDENT,
            search_space_id=course_id,
            concept_id=int(concept.id),
        )

        stages = listing["stages"]
        # Only stage 4 is served here; the other student's row is unseen.
        assert stages["available"] == [4]
        assert stages["offered"] == {"4": ["p01", "p02"]}
        assert stages["started"] == {"p01": [1]}
        assert stages["sessions"] == {"p02": {"2": finished[_STUDENT]}}
        assert stages["resume"] == {
            "session_id": mine,
            "stage": 1,
            "problem_id": "p01",
            "concept_id": int(concept.id),
            "difficulty": "intro",
        }
