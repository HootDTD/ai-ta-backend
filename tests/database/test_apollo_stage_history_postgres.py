"""The stage history reads on Postgres, as the student under RLS."""

from __future__ import annotations

from apollo.persistence.models import TutoringSession
from apollo.stages.history import (
    ResumableSession,
    load_stage_history,
    practised_problem_ids,
)
from apollo.stages.recommendation import FinishedAttempt
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000a1"
_OTHER = "00000000-0000-4000-8000-0000000000a2"


async def test_history_on_postgres(migrated_stages_db: str) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        course_id = int(course.id)
        for user_id in (_STUDENT, _OTHER):
            await _stages_runtime_db.add_user(db, user_id, course_id, "student")
        concept = await factories.make_concept(db, course_id)
        graded = await factories.make_problem(db, concept, "p01")
        walked = await factories.make_problem(db, concept, "p02", quarantined=True)
        open_now = await factories.make_problem(db, concept, "p03", difficulty="hard")

        async def _session(user_id: str, status: str = "ended") -> TutoringSession:
            return await factories.make_session(
                db,
                user_id=user_id,
                course_id=course_id,
                concept_id=int(concept.id),
                status=status,
            )

        summary = {"steps_total": 2, "shown": 0, "hinted_or_retried": 0}
        await factories.make_attempt(
            db,
            await _session(_STUDENT),
            graded,
            result="graded",
            diagnostic_report=factories.graded_report(70),
        )
        practice = await factories.make_attempt(db, await _session(_STUDENT), walked)
        await factories.make_stage_row(db, practice, 1, completed=True, summary=summary)
        live = await _session(_STUDENT, "active")
        current = await factories.make_attempt(db, live, open_now)
        await factories.make_stage_row(db, current, 3, opened=True)
        theirs = await factories.make_attempt(db, await _session(_OTHER), graded)
        await factories.make_stage_row(db, theirs, 2, opened=True)

        await _stages_runtime_db.as_runtime(db, _STUDENT)

        history = await load_stage_history(db, user_id=_STUDENT, course_id=course_id)

        assert set(history.problems) == {graded.id, walked.id, open_now.id}
        assert history.problems[int(graded.id)].grades[4]["band"] == "intermediate"
        assert history.problems[int(walked.id)].finished == {1}
        assert history.problems[int(open_now.id)].started == {3}
        assert history.latest_finished == {
            int(concept.id): FinishedAttempt(int(practice.id), 1, None, summary)
        }
        assert history.finished_by_concept == {concept.id: {1, 4}}
        assert history.resumable == ResumableSession(
            int(live.id), 3, "p03", int(concept.id), "hard"
        )
        assert await practised_problem_ids(db, user_id=_STUDENT, course_id=course_id) == {
            walked.id,
            open_now.id,
        }
