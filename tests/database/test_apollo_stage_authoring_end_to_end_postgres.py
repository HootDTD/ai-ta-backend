"""The whole chain on Postgres: a thin pool, a written problem, and its removal.

A student opens the picker, the worker writes and inserts a problem, and
retiring the course takes it away again. The teacher's deletes keep working.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from sqlalchemy import ScalarResult, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.api as apollo_api
import apollo.auth_deps as auth_deps
from apollo.persistence.models import Concept, Problem, ProvisioningRun
from apollo.persistence.stage_models import ProblemAuthoringJob, ProblemStepScript
from apollo.provisioning import concepts_api
from apollo.provisioning.authored_sets import api as authored_sets_api
from apollo.stages.authoring import jobs, pipeline, pull, worker
from apollo.stages.authoring.tests.test_checks_free import brief
from apollo.stages.selection import load_stage_pool
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from auth import AuthContext
from database.models import Course
from database.session import get_db_session
from tests.database import _stages_runtime_db
from tests.database.test_apollo_stage_authoring_pipeline_postgres import (
    _authored,
    _passing,
)

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000f1"
_TEACHER = "00000000-0000-4000-8000-0000000000f2"


@dataclass
class _World:
    maker: async_sessionmaker[AsyncSession]
    course_id: int
    concept_id: int

    async def open_picker(self) -> dict[str, Any]:
        """The ``stages`` block the real problem-list route sends the student."""

        async def session() -> AsyncIterator[AsyncSession]:
            async with self.maker() as db:
                yield db

        app = FastAPI()
        app.include_router(apollo_api.router)
        app.dependency_overrides[get_db_session] = session
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            response = await client.get(
                "/apollo/problems",
                params={"search_space_id": self.course_id, "concept_id": self.concept_id},
                headers={"Authorization": "Bearer tok"},
            )
        assert response.status_code == 200, response.text
        stages: dict[str, Any] = response.json()["stages"]
        return stages

    async def offered(self, stage: int) -> list[str]:
        async with self.maker() as db:
            pool = await load_stage_pool(
                db, user_id=_STUDENT, course_id=self.course_id, concept_id=self.concept_id
            )
        return [problem.id for problem in pool.offered(stage)]

    async def jobs(self) -> list[ProblemAuthoringJob]:
        async with self.maker() as db:
            rows = await db.scalars(
                select(ProblemAuthoringJob)
                .where(ProblemAuthoringJob.course_id == self.course_id)
                .order_by(ProblemAuthoringJob.id)
            )
            return list(rows)

    async def counts(self) -> tuple[int, int]:
        """The course's problems and step scripts."""
        async with self.maker() as db:
            found = [
                await db.scalar(
                    select(func.count()).select_from(table).where(table.course_id == self.course_id)
                )
                for table in (Problem, ProblemStepScript)
            ]
        return int(found[0] or 0), int(found[1] or 0)

    async def write_one(self) -> str:
        """The worker's next job, with a passing reply: the new problem's code."""
        assert await worker.process_next_authoring_job(
            lease_owner="w1", session_factory=self.maker, client=_passing()
        )
        (job,) = await self.jobs()
        assert job.state == "completed", (job.discard_check, job.discard_reason, job.last_error)
        return f"stages_{job.id}"

    async def retire(self) -> pull.Counts:
        async with self.maker() as db:
            counts = await pull.retire_course(db, course_id=self.course_id)
            await db.commit()
        return counts


@pytest_asyncio.fixture
async def world(
    pg_committing_sessions: tuple[async_sessionmaker[AsyncSession], str],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_World]:
    """A course with authoring on and one hand-written problem: a thin pool."""
    maker, slug_prefix = pg_committing_sessions
    async with maker() as db:
        course = Course(name="chain", slug=f"{slug_prefix}-chain", subject_name="Test")
        db.add(course)
        await db.flush()
        course_id = int(course.id)
        concept: Any = await factories.make_concept(db, course_id)
        concept.canonical_symbols = list(brief().canonical_symbols)
        await factories.make_problem(db, concept, "p01")
        await db.commit()
        concept_id = int(concept.id)
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(course_id))
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_COURSE_IDS", str(course_id))
    # What get_async_session, and so the top-up, would connect to.
    monkeypatch.setattr(
        "database.session._get_engine_and_factory_for_current_loop", lambda: (None, maker)
    )

    async def no_excerpts(_db: AsyncSession, **_kwargs: Any) -> tuple[()]:
        return ()

    monkeypatch.setattr(worker, "gather_excerpts", no_excerpts)
    _auth_as(monkeypatch, _STUDENT)
    yield _World(maker, course_id, concept_id)


async def test_picker_open_to_offered_problem_to_retired(world: _World) -> None:
    before = await world.open_picker()
    assert before["offered"]["4"] == ["p01"]
    assert [(job.state, job.difficulty) for job in await world.jobs()] == [("queued", "intro")]

    written = await world.write_one()

    offered = (await world.open_picker())["offered"]
    assert offered["4"] == offered["5"] == ["p01", written]
    assert await world.offered(1) == [written]
    assert await world.offered(5) == ["p01", written]

    assert (await world.retire()).problems == 1

    offered = (await world.open_picker())["offered"]
    assert offered["4"] == offered["5"] == ["p01"]
    assert await world.offered(1) == []
    assert await world.offered(5) == ["p01"]


async def test_practice_only_setting_keeps_the_new_problem_out_of_stages_4_and_5(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS", str(world.course_id))
    await world.open_picker()

    written = await world.write_one()

    assert await world.offered(1) == [written]
    assert await world.offered(5) == ["p01"]
    offered = (await world.open_picker())["offered"]
    assert offered["4"] == offered["5"] == ["p01"]


async def test_retire_during_a_job_inserts_nothing(world: _World) -> None:
    await world.open_picker()
    async with world.maker() as db:
        job = await jobs.claim_next(
            db, course_ids=[world.course_id], lease_owner="w1", lease=timedelta(minutes=20)
        )
    assert job is not None
    authored = await _authored(_passing())
    before = await world.counts()

    assert (await world.retire()).jobs == 1
    async with world.maker() as db:
        inserted = await pipeline.insert_problem(db, job, authored)

    assert inserted is None
    assert await world.counts() == before
    (row,) = await world.jobs()
    assert (row.state, row.last_error, row.result_problem_id) == ("failed", "course_retired", None)


async def test_teacher_deletes_with_a_model_written_problem_present(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real DDL, row security as the teacher. The 409 on the concept is today's
    answer for any concept that still has a problem."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course_id = int((await factories.make_course(db)).id)
        concept = await factories.make_concept(db, course_id)
        concept_id = int(concept.id)
        authored = await factories.make_problem(db, concept, "from_set")
        written = await factories.make_problem(db, concept, "stages_1", model_written=True)
        authored_id, written_id = int(authored.id), int(written.id)
        await factories.make_usable_script(db, written)
        for slot, state in enumerate(("completed", "discarded", "queued")):
            db.add(
                ProblemAuthoringJob(
                    course_id=course_id,
                    concept_id=concept_id,
                    difficulty="intro",
                    kind="problem",
                    slot=slot,
                    state=state,
                    result_problem_id=written_id if state == "completed" else None,
                )
            )
        uploaded = ProvisioningRun.authored_set(
            search_space_id=course_id,
            set_index=1,
            status="done",
            result_summary={"problems": [{"concept_problem_id": authored_id}]},
        )
        db.add(uploaded)
        await db.flush()
        set_id = int(uploaded.id)
        await _stages_runtime_db.add_user(db, _TEACHER, course_id, "teacher")
        await _stages_runtime_db.as_runtime(db, _TEACHER)
        # Identity only: the membership and role checks run for real.
        monkeypatch.setattr(
            auth_deps,
            "resolve_auth_context",
            lambda _request: AuthContext(user_id=_TEACHER, access_token="tok"),
        )

        app = FastAPI()
        app.include_router(concepts_api.router)
        app.include_router(authored_sets_api.router)
        app.dependency_overrides[get_db_session] = lambda: db
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = {"Authorization": "Bearer tok"}
            deleted_set = await client.delete(
                f"{authored_sets_api.router.prefix}/authored-sets/{set_id}", headers=headers
            )
            deleted_concept = await client.delete(
                f"{concepts_api.router.prefix}/teacher/concepts/{concept_id}", headers=headers
            )

        assert deleted_set.status_code == 200, deleted_set.text
        assert deleted_set.json()["removed_problems"] == 1
        assert deleted_concept.status_code == 409, deleted_concept.text
        await _stages_runtime_db.as_owner(db)
        left: ScalarResult[int] = await db.scalars(
            select(Problem.id).where(Problem.concept_id == concept_id)
        )
        assert list(left) == [written_id]
        assert await db.scalar(select(Concept.id).where(Concept.id == concept_id)) == concept_id
