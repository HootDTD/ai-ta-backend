"""Contracts section 4: emptying the course list keeps every protection.

The real routes, read as ``app_runtime`` under the migration's RLS policies.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import ScalarResult, func, select
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.api as apollo_api
import apollo.auth_deps as deps
from apollo.persistence.models import Concept, ProblemAttempt, TutoringSession
from apollo.projections.performance import class_performance
from apollo.stages.exam import submit as exam_submit
from apollo.stages.model import EXAM, WALKTHROUGH
from apollo.stages.tests import factories
from auth import AuthContext
from database.session import get_db_session
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_PRACTISING = "00000000-0000-4000-8000-0000000000a1"
_EXAMINEE = "00000000-0000-4000-8000-0000000000a2"
_TEACHER = "00000000-0000-4000-8000-0000000000b1"

_REFUSED_FOR_BOTH: dict[str, dict[str, Any] | None] = {
    "chat": {"message": "force is mass times acceleration"},
    "chat/stream": {"message": "force is mass times acceleration"},
    "retry": None,
    "next": {"difficulty": "intro"},
    "restart_problem": None,
}


async def _live_session(
    db: AsyncSession, *, user_id: str, concept: Concept, code: str, stage: int
) -> int:
    problem = await factories.make_problem(db, concept, code)
    session = await factories.make_session(
        db, user_id=user_id, course_id=int(concept.course_id), concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, stage, opened=True)
    await factories.make_message(db, session, attempt_id=int(attempt.id))
    return int(session.id)


def _client(db: AsyncSession) -> AsyncClient:
    async def _db() -> AsyncIterator[AsyncSession]:
        yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer tok"},
    )


async def test_emptied_list_keeps_refusals_and_teacher_totals(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "")
    handle_done = AsyncMock(return_value={"handler": "handle_done"})
    monkeypatch.setattr(apollo_api, "handle_done", handle_done)
    exam_done = AsyncMock(return_value={"handler": "handle_exam_done"})
    monkeypatch.setattr(exam_submit, "handle_exam_done", exam_done)

    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        course_id = int(course.id)
        for user_id, role in ((_PRACTISING, "student"), (_EXAMINEE, "student")):
            await _stages_runtime_db.add_user(db, user_id, course_id, role)
        await _stages_runtime_db.add_user(db, _TEACHER, course_id, "teacher")
        concept = await factories.make_concept(db, course_id)
        exam_id = await _live_session(
            db, user_id=_EXAMINEE, concept=concept, code="p01", stage=EXAM
        )
        await _stages_runtime_db.as_runtime(db, _TEACHER)
        before = await class_performance(db, search_space_id=course_id)
        assert before["totals"]["attempts"] == 1

        await _stages_runtime_db.as_owner(db)
        practice_id = await _live_session(
            db, user_id=_PRACTISING, concept=concept, code="p02", stage=WALKTHROUGH
        )

        async with _client(db) as client:
            for user_id, session_id in ((_PRACTISING, practice_id), (_EXAMINEE, exam_id)):
                monkeypatch.setattr(
                    deps,
                    "resolve_auth_context",
                    lambda _request, user_id=user_id: AuthContext(user_id, "tok"),
                )
                await _stages_runtime_db.as_owner(db)
                await _stages_runtime_db.as_runtime(db, user_id)
                base = f"/apollo/sessions/{session_id}"

                for route, body in _REFUSED_FOR_BOTH.items():
                    response = await client.post(f"{base}/{route}", json=body)
                    assert (response.status_code, response.json()["error_code"]) == (
                        409,
                        "wrong_stage_route",
                    ), route

                done = await client.post(f"{base}/done")
                if session_id == practice_id:
                    assert (done.status_code, done.json()["error_code"]) == (
                        409,
                        "wrong_stage_route",
                    )
                    exam_done.assert_not_awaited()
                else:
                    assert (done.status_code, done.json()) == (200, {"handler": "handle_exam_done"})

        exam_done.assert_awaited_once()
        assert exam_done.await_args is not None
        assert exam_done.await_args.kwargs["session_id"] == exam_id
        handle_done.assert_not_awaited()

        await _stages_runtime_db.as_owner(db)
        assert await db.scalar(select(func.count()).select_from(ProblemAttempt)) == 2
        statuses: ScalarResult[str] = await db.scalars(select(TutoringSession.status))
        assert list(statuses) == ["active", "active"]
        await _stages_runtime_db.as_runtime(db, _TEACHER)
        assert await class_performance(db, search_space_id=course_id) == before
