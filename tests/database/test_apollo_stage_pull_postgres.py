"""Rules 1 and 13: a model-written problem can be pulled, and a course retired,
without changing a student's history or breaking a live session."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.api as apollo_api
from apollo.overseer.problem_selector import list_problems_for_concept
from apollo.persistence.models import Concept, Problem, ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import ProblemAuthoringJob, StageAttempt
from apollo.stages.authoring import jobs, preflight, pull
from apollo.stages.errors import StageError
from apollo.stages.guards import require_stage_session
from apollo.stages.history import load_stage_history
from apollo.stages.model import EXAM, WALKTHROUGH
from apollo.stages.replay import replay_stored_grade
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from database.session import get_db_session
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_STUDENT = "00000000-0000-4000-8000-0000000000a1"


@dataclass(frozen=True)
class _World:
    db: AsyncSession
    course_id: int
    concept: Concept
    members: set[str] = field(default_factory=set)

    async def problem(self, code: str, *, model_written: bool = True) -> Problem:
        return await factories.make_problem(
            self.db, self.concept, code, model_written=model_written
        )

    async def attempt(
        self,
        problem: Problem,
        stage: int | None,
        *,
        status: str = "active",
        graded: bool = False,
        completed: bool = False,
        user_id: str = _STUDENT,
    ) -> tuple[int, int]:
        """A session on ``problem`` with one attempt: its session and attempt ids.

        A student has one active session per course, so a second live one needs
        another ``user_id``.
        """
        if user_id not in self.members:
            await _stages_runtime_db.add_user(self.db, user_id, self.course_id, "student")
            self.members.add(user_id)
        session = await factories.make_session(
            self.db,
            user_id=user_id,
            course_id=self.course_id,
            concept_id=int(self.concept.id),
            status=status,
        )
        attempt = await factories.make_attempt(
            self.db,
            session,
            problem,
            result="graded" if graded else None,
            diagnostic_report=factories.graded_report(82) if graded else None,
        )
        if stage is not None:
            await factories.make_stage_row(
                self.db, attempt, stage, opened=True, completed=completed
            )
        await factories.make_message(self.db, session, attempt_id=int(attempt.id))
        return int(session.id), int(attempt.id)

    async def status(self, session_id: int) -> str:
        return str(
            await self.db.scalar(
                select(TutoringSession.status).where(TutoringSession.id == session_id)
            )
        )

    async def pool(self) -> list[dict[str, Any]]:
        problems = await list_problems_for_concept(
            self.db, concept_id=int(self.concept.id), search_space_id=self.course_id
        )
        return [problem.model_dump() for problem in problems]


@pytest.fixture
async def world(migrated_stages_db: str) -> AsyncIterator[_World]:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        concept = await factories.make_concept(db, int(course.id))
        yield _World(db, int(course.id), concept)


def _user(n: int) -> str:
    return f"00000000-0000-4000-8000-0000000000c{n}"


async def _history_rows(db: AsyncSession) -> list[list[tuple[Any, ...]]]:
    tables = []
    for model in (ProblemAttempt, StageAttempt):
        columns = list(model.__table__.columns)
        result: Result[Any] = await db.execute(select(*columns).order_by(columns[0]))
        tables.append([tuple(row) for row in result])
    return tables


async def test_pull_inflight_session_gets_problem_withdrawn_not_500(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    _auth_as(monkeypatch, _STUDENT)
    problem = await world.problem("p01")
    other = await world.problem("p02")
    teach, _ = await world.attempt(problem, None)
    practice, _ = await world.attempt(problem, WALKTHROUGH, user_id=_user(1))
    exam, _ = await world.attempt(problem, EXAM, user_id=_user(2))
    elsewhere, _ = await world.attempt(other, None, user_id=_user(3))

    counts = await pull.pull_problem(
        world.db, course_id=world.course_id, problem_id=int(problem.id), reason="wrong figure"
    )
    await world.db.commit()

    assert counts == pull.Counts(problems=1, sessions=3)
    assert await world.status(elsewhere) == "active"
    assert problem.provenance["writer"] == "apollo_stages"
    assert problem.provenance["pulled"]["reason"] == "wrong figure"

    async def _db() -> AsyncIterator[AsyncSession]:
        yield world.db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url="http://test",
        headers={"Authorization": "Bearer tok"},
    ) as client:
        for route, body in (
            ("chat", {"message": "force is mass times acceleration"}),
            ("done", None),
        ):
            response = await client.post(f"/apollo/sessions/{teach}/{route}", json=body)
            assert (response.status_code, response.json()["error_code"]) == (
                409,
                "problem_withdrawn",
            ), route

    for session_id, stage in ((practice, WALKTHROUGH), (exam, EXAM)):
        with pytest.raises(StageError) as refused:
            await require_stage_session(
                world.db, session_id=session_id, stages=(stage,), write=True
            )
        assert refused.value.status_code == 409


async def test_pull_finished_exam_still_replays_report(world: _World) -> None:
    problem = await world.problem("p01")
    session_id, attempt_id = await world.attempt(problem, EXAM, status="ended", graded=True)
    before = await replay_stored_grade(world.db, session_id=session_id, attempt_id=attempt_id)

    await pull.pull_model_written(world.db, course_id=world.course_id, reason="bad")

    after = await replay_stored_grade(world.db, session_id=session_id, attempt_id=attempt_id)
    assert after == before
    assert after["already_graded"] is True


async def test_pull_keeps_finished_marks(world: _World) -> None:
    problem = await world.problem("p01")
    await world.attempt(problem, WALKTHROUGH, status="ended", completed=True)
    await world.attempt(problem, EXAM, status="ended", graded=True)
    before = await load_stage_history(world.db, user_id=_STUDENT, course_id=world.course_id)
    assert before.problems[int(problem.id)].finished == {WALKTHROUGH, EXAM}

    await pull.pull_model_written(world.db, course_id=world.course_id, reason="bad")

    assert await load_stage_history(world.db, user_id=_STUDENT, course_id=world.course_id) == before


async def test_pull_touches_no_attempt_row(world: _World) -> None:
    problem = await world.problem("p01")
    await world.attempt(problem, None)
    await world.attempt(problem, WALKTHROUGH, user_id=_user(1))
    await world.attempt(problem, EXAM, status="ended", graded=True, user_id=_user(2))
    before = await _history_rows(world.db)

    course = world.course_id
    await pull.pull_problem(world.db, course_id=course, problem_id=int(problem.id), reason="x")
    await pull.restore(world.db, course_id=course, reason="x")
    await pull.retire_course(world.db, course_id=course)

    assert await _history_rows(world.db) == before


async def test_retire_course_restores_the_pre_stage_pool(world: _World) -> None:
    await world.problem("hand", model_written=False)
    old = await world.problem("old_generator", model_written=False)
    old.solution_source = "generated"  # type: ignore[assignment]
    await world.db.flush()
    before = await world.pool()

    practised = await world.problem("new1")
    examined = await world.problem("new2")
    stage_session, _ = await world.attempt(await world.problem("new3"), WALKTHROUGH)
    exam_session, _ = await world.attempt(old, EXAM, user_id=_user(1))
    teach_on_new, _ = await world.attempt(practised, None, user_id=_user(2))
    teach_on_hand, _ = await world.attempt(old, None, user_id=_user(3))
    assert await world.pool() != before

    counts = await pull.retire_course(world.db, course_id=world.course_id)

    assert counts == pull.Counts(problems=3, sessions=3)
    assert await world.pool() == before
    assert examined.provenance["pulled"]["reason"] == "course_retired"
    assert [
        await world.status(s) for s in (stage_session, exam_session, teach_on_new, teach_on_hand)
    ] == ["ended", "ended", "ended", "active"]

    again = await pull.retire_course(world.db, course_id=world.course_id)
    assert again == pull.Counts()


async def test_retire_fails_open_jobs_and_the_old_owner_cannot_complete(world: _World) -> None:
    await jobs.enqueue(
        world.db,
        course_id=world.course_id,
        concept_id=int(world.concept.id),
        difficulty="intro",
        slots=2,
    )
    claimed = await jobs.claim_next(
        world.db, course_ids=[world.course_id], lease_owner="w1", lease=timedelta(minutes=20)
    )
    assert claimed is not None

    counts = await pull.retire_course(world.db, course_id=world.course_id)
    await world.db.commit()

    assert counts == pull.Counts(jobs=2)
    assert not await jobs.complete(world.db, claimed, result_problem_id=None, model="m")
    rows: Result[Any] = await world.db.execute(
        select(ProblemAuthoringJob.state, ProblemAuthoringJob.last_error).where(
            ProblemAuthoringJob.course_id == world.course_id
        )
    )
    assert [tuple(row) for row in rows] == [("failed", "course_retired")] * 2


async def test_restore_leaves_problems_pulled_for_another_reason(world: _World) -> None:
    wrong = await world.problem("p01")
    fine = await world.problem("p02")
    course = world.course_id
    await pull.pull_problem(world.db, course_id=course, problem_id=int(wrong.id), reason="wrong")
    await pull.retire_course(world.db, course_id=course)

    counts = await pull.restore(world.db, course_id=course, reason="course_retired")

    assert counts == pull.Counts(problems=1)
    assert fine.quarantined_at is None and "pulled" not in fine.provenance
    assert wrong.quarantined_at is not None and wrong.provenance["pulled"]["reason"] == "wrong"
    one = await pull.restore(world.db, course_id=course, reason="wrong", problem_id=int(fine.id))
    assert one == pull.Counts()
    assert wrong.quarantined_at is not None


async def test_pull_refuses_a_problem_of_another_course(world: _World) -> None:
    elsewhere = await factories.make_course(world.db)
    concept = await factories.make_concept(world.db, int(elsewhere.id))
    foreign = await factories.make_problem(world.db, concept, model_written=True)

    counts = await pull.pull_problem(
        world.db, course_id=world.course_id, problem_id=int(foreign.id), reason="x"
    )

    assert counts is None
    assert foreign.quarantined_at is None


async def test_a_hand_written_problem_can_be_pulled_by_id_but_not_with_all(world: _World) -> None:
    hand = await world.problem("hand", model_written=False)
    course = world.course_id

    everything = await pull.pull_model_written(world.db, course_id=course, reason="x")
    assert everything == pull.Counts()
    assert hand.quarantined_at is None

    one = await pull.pull_problem(world.db, course_id=course, problem_id=int(hand.id), reason="x")
    assert one == pull.Counts(problems=1)
    again = await pull.pull_problem(world.db, course_id=course, problem_id=int(hand.id), reason="y")
    assert again == pull.Counts()
    assert hand.provenance["pulled"]["reason"] == "x"


async def test_preflight_and_listing_read_the_migrated_schema(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The table check names real schemas, which SQLite does not have."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    problem = await world.problem("p01")
    await factories.make_usable_script(world.db, problem)
    await jobs.enqueue(
        world.db,
        course_id=world.course_id,
        concept_id=int(world.concept.id),
        difficulty="intro",
        slots=1,
    )

    findings = await preflight.run_preflight(world.db, course_id=world.course_id)

    by_name = {finding.name: finding for finding in findings}
    assert by_name["stage_tables"].status == "ok"
    assert by_name["pool"].detail.endswith("teachable=1 scripted=1 model_written=1")
    assert by_name["jobs"].detail == "open=1 deferred=0 paused=0"
    (listed,) = await preflight.list_model_written(world.db, course_id=world.course_id)
    assert (listed.code, listed.state) == ("p01", "live")
    (job,) = await preflight.recent_jobs(world.db, course_id=world.course_id)
    assert job.state == "queued"
