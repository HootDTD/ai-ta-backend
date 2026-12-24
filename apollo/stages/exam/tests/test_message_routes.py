"""``POST /apollo/sessions/{id}/exam/message``, and the routes an Exam refuses."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.api as apollo_api
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.handlers.chat_stream import get_turn_session_opener
from apollo.persistence.models import TutoringMessage
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from database.session import get_db_session

_HEADERS = {"Authorization": "Bearer tok"}
_BODY = {"message": "force is mass times acceleration"}


@dataclass
class _Env:
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]

    def seed(self, stage: int | None) -> int:
        async def _rows() -> int:
            async with self.sessions() as db:
                concept = await factories.make_concept(db, TEST_SPACE_ID)
                problem = await factories.make_problem(db, concept)
                session = await factories.make_session(
                    db,
                    user_id=TEST_USER_ID,
                    course_id=TEST_SPACE_ID,
                    concept_id=int(concept.id),
                )
                attempt = await factories.make_attempt(db, session, problem)
                if stage is not None:
                    await factories.make_stage_row(db, attempt, stage)
                await db.commit()
                return int(session.id)

        return asyncio.run(_rows())

    def post(self, session_id: int, route: str) -> Response:
        return self.client.post(
            f"/apollo/sessions/{session_id}/{route}", json=_BODY, headers=_HEADERS
        )

    def messages(self) -> int:
        async def _count() -> int:
            async with self.sessions() as db:
                return int(await db.scalar(select(func.count()).select_from(TutoringMessage)) or 0)

        return asyncio.run(_count())


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    _auth_as(monkeypatch, TEST_USER_ID)
    engine = asyncio.run(factories.create_sqlite_stage_db())
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _db() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None
    app.dependency_overrides[get_turn_session_opener] = lambda: sessions
    yield _Env(TestClient(app), sessions)
    asyncio.run(engine.dispose())


def test_exam_message_is_stored_and_acknowledged(env: _Env) -> None:
    response = env.post(env.seed(5), "exam/message")

    assert response.status_code == 200
    assert response.json()["received"] is True
    assert response.json()["message"]["content"] == _BODY["message"]
    assert env.messages() == 1


@pytest.mark.parametrize("stage", [1, None])
def test_exam_message_on_a_stage_1_or_4_session_is_wrong_stage_route(
    env: _Env, stage: int | None
) -> None:
    response = env.post(env.seed(stage), "exam/message")

    assert (response.status_code, response.json()["error_code"]) == (409, "wrong_stage_route")
    assert env.messages() == 0


def test_chat_routes_refuse_stage5(env: _Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """Rule 7: the chat routes would answer, so an Exam cannot use them."""
    chat, stream = AsyncMock(), MagicMock()
    monkeypatch.setattr(apollo_api, "handle_chat", chat)
    monkeypatch.setattr(apollo_api, "stream_chat_turn", stream)
    session_id = env.seed(5)

    for route in ("chat", "chat/stream"):
        response = env.post(session_id, route)
        assert (response.status_code, response.json()["error_code"]) == (409, "wrong_stage_route")

    chat.assert_not_awaited()
    stream.assert_not_called()
    assert env.messages() == 0
