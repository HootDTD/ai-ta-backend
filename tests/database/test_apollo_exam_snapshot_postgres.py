"""The Exam's snapshot on real Postgres, and the whole Exam through its routes."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.api as apollo_api
import apollo.hoot_bridge.session_init as session_init
from apollo.handlers.lifecycle import handle_get_session
from apollo.ontology import KGGraph
from apollo.overseer.topic_score import TopicScoreResult
from apollo.persistence.models import Problem, ProblemAttempt, SessionPhase, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.exam.submit import handle_exam_done
from apollo.stages.guards import load_stage_context
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _auth_as
from database.models import Course
from database.session import get_db_session

pytestmark = pytest.mark.integration

# A verdict for the empty reference graph the patched problem returns.
_NO_IDEAS: dict[str, Any] = {
    "per_step": {},
    "procedure_scores": {},
    "confidences": {},
    "negotiation_counts": {"dual": 0, "disputed": 0, "paraphrased": 0, "skipped": 0},
}
_Maker = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _seed_problem(maker: _Maker, slug_prefix: str) -> tuple[int, int, int]:
    """(course_id, concept_id, problem_id)."""
    async with maker() as db:
        course = Course(name="Exam", slug=f"{slug_prefix}-snap", subject_name="Physics")
        db.add(course)
        await db.flush()
        concept = await factories.make_concept(db, int(course.id))
        problem = await factories.make_problem(db, concept)
        await db.commit()
        return int(course.id), int(concept.id), int(problem.id)


@contextmanager
def _grading_patches(problem_id: int) -> Iterator[None]:
    """No model or Neo4j call runs."""
    problem = MagicMock()
    problem.id = "p01"
    problem.database_id = problem_id
    problem.problem_text = "text"
    problem.concept_id = "bernoulli_principle"
    problem.reference_solution = []
    problem.to_kg_graph.return_value = KGGraph()
    replaced: dict[str, Any] = {
        "_find_problem": AsyncMock(return_value=problem),
        "KGStore.read_graph": AsyncMock(return_value=KGGraph()),
        "KGStore.stamp_graded_at": AsyncMock(),
        "compute_transcript_coverage_with_spans": AsyncMock(return_value=(_NO_IDEAS, {})),
        "compute_topic_score": MagicMock(return_value=TopicScoreResult(80, "B", 0.8, 0.0, ())),
        "compute_rubric": MagicMock(return_value={"overall": {"score": 0, "letter": "F"}}),
        "generate_diagnostic": MagicMock(return_value="narrative"),
        "write_artifacts": AsyncMock(return_value=None),
    }
    patchers = [patch(f"apollo.handlers.done.{name}", new=new) for name, new in replaced.items()]
    for patcher in patchers:
        patcher.start()
    try:
        yield
    finally:
        for patcher in reversed(patchers):
            patcher.stop()


async def test_stale_claim_reads_as_writing_and_a_new_submit_is_accepted(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """A grade that died holding the claim leaves the student able to submit."""
    maker, slug_prefix = pg_committing_sessions
    course_id, concept_id, problem_id = await _seed_problem(maker, slug_prefix)
    user_id = str(uuid.uuid4())
    async with maker() as db:
        problem = await db.get(Problem, problem_id)
        assert problem is not None
        session = await factories.make_session(
            db, user_id=user_id, course_id=course_id, concept_id=concept_id
        )
        attempt = await factories.make_attempt(db, session, problem)
        await factories.make_stage_row(db, attempt, 5)
        await factories.make_message(db, session, attempt_id=int(attempt.id))
        session_id = int(session.id)
        await db.commit()

    async def _claimed(minutes_ago: int) -> str:
        async with maker() as db:
            await db.execute(
                update(TutoringSession)
                .where(TutoringSession.id == session_id)
                .values(
                    phase=SessionPhase.SOLVING.value,
                    updated_at=datetime.now(UTC) - timedelta(minutes=minutes_ago),
                )
            )
            await db.commit()
        async with maker() as db:
            out = await handle_get_session(db=db, neo=None, session_id=session_id)
        return str(out["exam"]["state"])

    with _grading_patches(problem_id):
        assert await _claimed(14) == "grading"
        assert await _claimed(16) == "writing"
        async with maker() as db:
            ctx = await load_stage_context(db, session_id=session_id)
            graded = await handle_exam_done(
                db, neo=None, session_id=session_id, user_id=user_id, ctx=ctx
            )

    assert "already_graded" not in graded
    assert graded["rubric"]["overall"]["score"] == 80


async def test_exam_session_starts_messages_submits_and_reads_back_through_the_routes(
    pg_committing_sessions: tuple[_Maker, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """Stage 5 is served: a reload shows the report the submit returned."""
    maker, slug_prefix = pg_committing_sessions
    course_id, concept_id, problem_id = await _seed_problem(maker, slug_prefix)
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(course_id))
    monkeypatch.setenv("APOLLO_SESSION_PERSONALIZATION_ENABLED", "0")
    monkeypatch.setattr(session_init, "_schedule_grounding_bundle", MagicMock())
    _auth_as(monkeypatch, str(uuid.uuid4()))

    async def _db() -> AsyncIterator[AsyncSession]:
        async with maker() as db:
            yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None

    transport = httpx.ASGITransport(app=app)
    with _grading_patches(problem_id):
        async with httpx.AsyncClient(
            transport=transport, base_url="http://test", headers={"Authorization": "Bearer tok"}
        ) as client:
            started = await client.post(
                "/apollo/sessions",
                json={
                    "search_space_id": course_id,
                    "concept_id": concept_id,
                    "difficulty": "intro",
                    "problem_id": "p01",
                    "stage": 5,
                },
            )
            assert started.status_code == 200, started.text
            assert started.json()["stage"] == 5
            url = f"/apollo/sessions/{started.json()['session_id']}"

            for part in ("first part of the answer", "second part"):
                sent = await client.post(f"{url}/exam/message", json={"message": part})
                assert sent.status_code == 200, sent.text
            writing = (await client.get(url)).json()

            done = await client.post(f"{url}/done")
            assert done.status_code == 200, done.text
            read_back = (await client.get(url)).json()

    assert (writing["stage"], writing["exam"]) == (5, {"state": "writing"})
    assert "report" not in writing
    assert [m["content"] for m in writing["messages"]] == [
        "first part of the answer",
        "second part",
    ]
    assert read_back["exam"] == {"state": "graded"}
    graded = done.json()
    assert read_back["report"] == {
        key: graded[key]
        for key in ("rubric", "diagnostic_narrative", "coverage", "topics", "feedback")
        if key in graded
    }
    assert "topics" in read_back["report"]


async def _seed_exam(maker: _Maker, slug_prefix: str) -> tuple[int, int, str, int]:
    """One answered Exam: (session_id, attempt_id, user_id, problem_id)."""
    course_id, concept_id, problem_id = await _seed_problem(maker, slug_prefix)
    user_id = str(uuid.uuid4())
    async with maker() as db:
        problem = await db.get(Problem, problem_id)
        assert problem is not None
        session = await factories.make_session(
            db, user_id=user_id, course_id=course_id, concept_id=concept_id
        )
        attempt = await factories.make_attempt(db, session, problem)
        await factories.make_stage_row(db, attempt, 5)
        await factories.make_message(db, session, attempt_id=int(attempt.id))
        ids = int(session.id), int(attempt.id)
        await db.commit()
    return (*ids, user_id, problem_id)


async def _submit_exam(maker: _Maker, session_id: int, user_id: str) -> dict[str, Any]:
    async with maker() as db:
        ctx = await load_stage_context(db, session_id=session_id)
        return await handle_exam_done(db, neo=None, session_id=session_id, user_id=user_id, ctx=ctx)


async def test_a_reload_during_grading_never_sees_a_report_without_its_topics(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """The page stops polling at the first report it gets, so the report has to
    land in the same commit as the grade."""
    maker, slug_prefix = pg_committing_sessions
    session_id, _, user_id, problem_id = await _seed_exam(maker, slug_prefix)
    reloads: list[dict[str, Any]] = []

    async def _reload(*_args: object, **_kwargs: object) -> None:
        async with maker() as db:
            reloads.append(await handle_get_session(db=db, neo=None, session_id=session_id))

    feedback = {"headline": "Most of it landed."}
    with (
        _grading_patches(problem_id),
        patch("apollo.handlers.done.write_artifacts", new=_reload),
        patch(
            "apollo.handlers.done.generate_diagnostic",
            new=MagicMock(return_value=("narrative", feedback)),
        ),
    ):
        graded = await _submit_exam(maker, session_id, user_id)

    (mid,) = reloads
    assert mid["exam"] == {"state": "graded"}
    assert mid["report"]["topics"] == graded["topics"]
    assert mid["report"]["feedback"] == feedback


async def test_a_report_write_that_fails_inside_the_grade_keeps_the_grade(
    pg_committing_sessions: tuple[_Maker, str], caplog: pytest.LogCaptureFixture
) -> None:
    """The report joins the grade's transaction without being able to undo it."""
    maker, slug_prefix = pg_committing_sessions
    session_id, attempt_id, user_id, problem_id = await _seed_exam(maker, slug_prefix)

    async def _broken(db: AsyncSession, **_kwargs: object) -> None:
        await db.execute(text("SELECT 1 / 0"))

    with (
        _grading_patches(problem_id),
        patch("apollo.handlers.done._write_exam_report", new=_broken),
    ):
        graded = await _submit_exam(maker, session_id, user_id)

    async with maker() as db:
        attempt = await db.get(ProblemAttempt, attempt_id)
        report = await db.scalar(
            select(StageAttempt.report).where(StageAttempt.attempt_id == attempt_id)
        )
    assert attempt is not None and attempt.result == "graded"
    assert graded["xp_earned"] > 0
    assert "apollo_exam_report_not_stored" in caplog.text
    # The submit's own write after the grade still lands it.
    assert report == {"topics": graded["topics"]}
