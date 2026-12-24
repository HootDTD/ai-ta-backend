"""The stage snapshot on Postgres, read as the student under RLS."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from apollo.handlers import lifecycle
from apollo.ontology import KGGraph
from apollo.stages.practice import snapshot as practice_snapshot
from apollo.stages.tests import factories
from tests.database import _stages_runtime_db

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000a1"


async def test_snapshot_on_postgres(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """RLS lets the student read their stage row, the later session and the pulled problem."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    store = MagicMock()
    store.read_graph = AsyncMock(return_value=KGGraph())
    monkeypatch.setattr(lifecycle, "KGStore", MagicMock(return_value=store))
    build = AsyncMock(return_value={})
    monkeypatch.setattr(practice_snapshot, "build", build)

    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        await _stages_runtime_db.add_user(db, _STUDENT, int(course.id), "student")
        concept = await factories.make_concept(db, int(course.id))
        pulled = await factories.make_problem(db, concept, quarantined=True)
        walked = await factories.make_session(
            db,
            user_id=_STUDENT,
            course_id=int(course.id),
            concept_id=int(concept.id),
            status="ended",
        )
        attempt = await factories.make_attempt(db, walked, pulled)
        await factories.make_stage_row(db, attempt, 1, opened=True)
        await factories.make_message(
            db,
            walked,
            role="apollo",
            attempt_id=int(attempt.id),
            metadata={"intent": "hoot_tutor", "tutor": {"step": 1, "usage": {"tokens": 9}}},
        )
        live = await factories.make_session(
            db, user_id=_STUDENT, course_id=int(course.id), concept_id=int(concept.id)
        )

        await _stages_runtime_db.as_runtime(db, _STUDENT)
        out = await lifecycle.handle_get_session(db=db, neo=None, session_id=int(walked.id))

        assert (out["stage"], out["closed"]["reason_code"]) == (1, "problem_withdrawn")
        assert out["problem"]["concept_id"] == concept.slug
        assert [m["step"] for m in out["messages"]] == [1]
        build.assert_awaited_once()
        assert live.id > walked.id

        await _stages_runtime_db.as_owner(db)
        pulled.quarantined_at = None  # type: ignore[assignment]
        await db.flush()
        await _stages_runtime_db.as_runtime(db, _STUDENT)
        out = await lifecycle.handle_get_session(db=db, neo=None, session_id=int(walked.id))

        assert out["closed"]["reason_code"] == "replaced"
