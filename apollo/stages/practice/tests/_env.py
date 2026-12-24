"""The Apollo app over one SQLite database, for the two practice routes."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, TypeVar, cast

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import Result, Table, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

import apollo.api as apollo_api
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.handlers.chat_stream import get_turn_session_opener
from apollo.persistence.models import StudentProgress, TutoringMessage
from apollo.stages.practice.tests import _seed
from apollo.stages.script_schema import StoredScript
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from database.models import Base
from database.session import get_db_session

HEADERS = {"Authorization": "Bearer tok"}
_T = TypeVar("_T")


async def turn_engine() -> AsyncEngine:
    engine = await factories.create_sqlite_stage_db()
    async with engine.begin() as conn:
        await conn.run_sync(
            Base.metadata.create_all, tables=[cast(Table, StudentProgress.__table__)]
        )
    return engine


@dataclass
class Env:
    app: FastAPI
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]

    def run(self, work: Callable[[AsyncSession], Awaitable[_T]]) -> _T:
        async def _go() -> _T:
            async with self.sessions() as db:
                result = await work(db)
                await db.commit()
                return result

        return asyncio.run(_go())

    def seed(
        self,
        *,
        written: StoredScript | None = None,
        name: str = "fluid_bernoulli_01",
        stage: int = 1,
        course_id: int = TEST_SPACE_ID,
    ) -> _seed.Seeded:
        return self.run(
            lambda db: _seed.seed_scripted(
                db,
                user_id=TEST_USER_ID,
                course_id=course_id,
                written=written,
                name=name,
                stage=stage,
            )
        )

    def turn(
        self,
        session_id: int,
        action: str,
        rev: int,
        message: str | None = None,
        *,
        stream: bool = False,
    ) -> Response:
        body: dict[str, Any] = {"action": action, "rev": rev}
        if message is not None:
            body["message"] = message
        suffix = "/stream" if stream else ""
        return self.client.post(
            f"/apollo/sessions/{session_id}/practice/turn{suffix}", json=body, headers=HEADERS
        )

    def messages(self, session_id: int) -> list[tuple[str, str]]:
        async def _rows(db: AsyncSession) -> list[tuple[str, str]]:
            result: Result[Any] = await db.execute(
                select(TutoringMessage.role, TutoringMessage.content)
                .where(TutoringMessage.session_id == session_id)
                .order_by(TutoringMessage.turn_index)
            )
            return [(str(row.role), str(row.content)) for row in result]

        return self.run(_rows)


@contextmanager
def open_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[Env]:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    _auth_as(monkeypatch, TEST_USER_ID)
    engine = asyncio.run(turn_engine())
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
    with TestClient(app) as client:
        yield Env(app, client, sessions)
    asyncio.run(engine.dispose())
