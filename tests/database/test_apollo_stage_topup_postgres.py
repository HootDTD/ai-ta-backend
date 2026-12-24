"""The top-up a student request may run: one count and one insert."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, NoReturn

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.agent.structured_llm as structured_llm
import apollo.api as apollo_api
import apollo.stages.sympy_eval as sympy_eval
from apollo.persistence.models import Concept, Problem
from apollo.persistence.stage_models import ProblemAuthoringJob
from apollo.stages import topup_hook
from apollo.stages.authoring import topup
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from database.models import Course
from database.session import get_db_session

_STUDENT = "00000000-0000-4000-8000-0000000000e1"
_OTHER = "00000000-0000-4000-8000-0000000000e2"


@dataclass(frozen=True)
class _World:
    maker: async_sessionmaker[AsyncSession]
    course_id: int
    concept_id: int
    foreign_concept_id: int

    async def add_problem(
        self, code: str, difficulty: str = "intro", *, quarantined: bool = False
    ) -> int:
        async with self.maker() as db:
            concept = await db.get(Concept, self.concept_id)
            assert concept is not None
            problem = await factories.make_problem(
                db, concept, code, difficulty, quarantined=quarantined
            )
            await db.commit()
            return int(problem.id)

    async def attempt(self, problem_id: int, user_id: str) -> None:
        async with self.maker() as db:
            session = await factories.make_session(
                db, user_id=user_id, course_id=self.course_id, status="ended"
            )
            problem = await db.get(Problem, problem_id)
            assert problem is not None
            await factories.make_attempt(db, session, problem)
            await db.commit()

    async def queued(self) -> list[tuple[int, str, int]]:
        async with self.maker() as db:
            rows: Result[Any] = await db.execute(
                select(
                    ProblemAuthoringJob.concept_id,
                    ProblemAuthoringJob.difficulty,
                    ProblemAuthoringJob.slot,
                )
                .where(
                    ProblemAuthoringJob.course_id == self.course_id,
                    ProblemAuthoringJob.state == "queued",
                )
                .order_by(ProblemAuthoringJob.difficulty, ProblemAuthoringJob.slot)
            )
            return [(r["concept_id"], r["difficulty"], r["slot"]) for r in rows.mappings()]

    async def topup(self, difficulty: str | None, *, concept_id: int | None = None) -> bool:
        return await topup.schedule_topup(
            course_id=self.course_id,
            concept_id=self.concept_id if concept_id is None else concept_id,
            difficulty=difficulty,
            user_id=_STUDENT,
            session_factory=self.maker,
        )


@pytest_asyncio.fixture
async def world(
    pg_committing_sessions: tuple[async_sessionmaker[AsyncSession], str],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_World]:
    maker, slug_prefix = pg_committing_sessions
    async with maker() as db:
        ids = []
        for name in ("own", "foreign"):
            course = Course(name=name, slug=f"{slug_prefix}-{name}", subject_name="Test")
            db.add(course)
            await db.flush()
            concept = await factories.make_concept(db, int(course.id))
            ids.append((int(course.id), int(concept.id)))
        await db.commit()
    (course_id, concept_id), (_, foreign_concept_id) = ids
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(course_id))
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_COURSE_IDS", str(course_id))
    # What get_async_session and the route's session would connect to.
    monkeypatch.setattr(
        "database.session._get_engine_and_factory_for_current_loop", lambda: (None, maker)
    )
    yield _World(maker, course_id, concept_id, foreign_concept_id)


async def test_topup_queues_only_when_fewer_than_two_unseen(world: _World) -> None:
    """Seen means attempted by this student; withdrawn problems are not there."""
    first = await world.add_problem("p1")
    await world.add_problem("p2")
    await world.add_problem("gone", quarantined=True)
    await world.attempt(first, _OTHER)

    assert await world.topup("intro") is False
    assert await world.queued() == []

    await world.attempt(first, _STUDENT)
    assert await world.topup("intro") is True
    assert await world.queued() == [(world.concept_id, "intro", 0)]
    # Already open still answers True: a problem is being written.
    assert await world.topup("intro") is True
    assert await world.queued() == [(world.concept_id, "intro", 0)]


async def test_topup_without_a_difficulty_covers_each_one_the_concept_has(world: _World) -> None:
    await world.add_problem("p1")
    await world.add_problem("p2")
    await world.add_problem("h1", "hard")

    assert await world.topup(None) is True
    assert await world.queued() == [(world.concept_id, "hard", 0)]
    # A difficulty with nothing at all, asked for by name, gets both slots.
    assert await world.topup("standard") is True
    assert await world.queued() == [
        (world.concept_id, "hard", 0),
        (world.concept_id, "standard", 0),
        (world.concept_id, "standard", 1),
    ]


async def test_topup_refuses_a_concept_of_another_course(world: _World) -> None:
    """The picker passes the request's concept_id on unchecked."""
    assert await world.topup("intro", concept_id=world.foreign_concept_id) is False
    assert await world.queued() == []


async def test_topup_off_runs_no_query(world: _World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_COURSE_IDS", "")

    def _no_session() -> NoReturn:
        raise AssertionError("a session was opened")

    assert (
        await topup.schedule_topup(
            course_id=world.course_id,
            concept_id=world.concept_id,
            difficulty="intro",
            user_id=_STUDENT,
            session_factory=_no_session,
        )
        is False
    )


async def test_topup_database_error_returns_false(
    world: _World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def _down() -> NoReturn:
        raise OSError("database is down")

    monkeypatch.setattr("database.session._get_engine_and_factory_for_current_loop", _down)

    queued = await topup_hook.request_topup(
        course_id=world.course_id,
        concept_id=world.concept_id,
        difficulty="intro",
        user_id=_STUDENT,
    )

    assert queued is False
    assert "database is down" in caplog.text


async def test_picker_request_makes_no_llm_or_sympy_call(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 14: opening the picker on a thin pool queues a job and writes nothing."""
    await world.add_problem("p1")
    called: list[str] = []

    def _forbidden(*_args: Any, **_kwargs: Any) -> NoReturn:
        called.append("call")
        raise AssertionError("authoring work ran in a student request")

    monkeypatch.setattr(structured_llm, "call_structured", _forbidden)
    monkeypatch.setattr(sympy_eval, "evaluate", _forbidden)
    _auth_as(monkeypatch, _STUDENT)

    async def _request_session() -> AsyncIterator[AsyncSession]:
        async with world.maker() as db:
            yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    app.dependency_overrides[get_db_session] = _request_session

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/apollo/problems",
            params={"search_space_id": world.course_id, "concept_id": world.concept_id},
            headers={"Authorization": "Bearer tok"},
        )

    assert response.status_code == 200, response.text
    assert "stages" in response.json()
    assert await world.queued() == [(world.concept_id, "intro", 0)]
    assert called == []
