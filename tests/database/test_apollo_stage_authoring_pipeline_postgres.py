"""Rule 12 and 13 on Postgres: what a job leaves in the database (contracts 8).

The worker opens its own sessions, so these use real committing ones.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from decimal import Decimal
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apollo.overseer.problem_selector import list_problems_for_concept
from apollo.persistence.models import Concept, Problem
from apollo.persistence.stage_models import ProblemAuthoringJob, ProblemStepScript
from apollo.stages.authoring import jobs, pipeline, worker
from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.tests.test_checks_free import brief, fixture_draft
from apollo.stages.scripts import load_usable_script
from apollo.stages.tests import factories
from apollo.stages.tests.test_script_writer import APITimeoutError, _Client, _reply
from config.settings import APOLLO_STAGES_ENV_NAMES
from database.models import Course

pytestmark = pytest.mark.integration

_GRADED = ("positive_terms", "lower_bound", "choose_series", "conclude")


@dataclass
class _World:
    maker: async_sessionmaker[AsyncSession]
    course_id: int
    concept_id: int
    job_id: int

    async def job(self) -> ProblemAuthoringJob:
        async with self.maker() as db:
            row = await db.get(ProblemAuthoringJob, self.job_id)
            assert row is not None
            return row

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

    async def run(self, client: _Client) -> bool:
        return await worker.process_next_authoring_job(
            lease_owner="w1", session_factory=self.maker, client=client
        )


@pytest.fixture(autouse=True)
def excerpt_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Retrieval is not under test: record what the worker asks it for."""
    calls: list[dict[str, Any]] = []

    async def gather(_db: AsyncSession, **kwargs: Any) -> tuple[()]:
        calls.append(kwargs)
        return ()

    monkeypatch.setattr(worker, "gather_excerpts", gather)
    return calls


@pytest_asyncio.fixture
async def world(
    pg_committing_sessions: tuple[async_sessionmaker[AsyncSession], str],
    monkeypatch: pytest.MonkeyPatch,
) -> AsyncIterator[_World]:
    maker, slug_prefix = pg_committing_sessions
    async with maker() as db:
        course = Course(name="pipeline", slug=f"{slug_prefix}-pipeline", subject_name="Test")
        db.add(course)
        await db.flush()
        course_id = int(course.id)
        concept: Any = await factories.make_concept(db, course_id)
        concept.canonical_symbols = list(brief().canonical_symbols)
        await jobs.enqueue(
            db, course_id=course_id, concept_id=int(concept.id), difficulty="intro", slots=1
        )
        job_id = await db.scalar(
            select(ProblemAuthoringJob.id).where(ProblemAuthoringJob.course_id == course_id)
        )
        await db.commit()
        concept_id = int(concept.id)
    tables_ready, courses, authoring = APOLLO_STAGES_ENV_NAMES[:3]
    monkeypatch.setenv(tables_ready, "1")
    monkeypatch.setenv(courses, str(course_id))
    monkeypatch.setenv(authoring, str(course_id))
    yield _World(maker, course_id, concept_id, int(job_id or 0))


def _cold(value: str | None = None) -> Any:
    return _reply(
        {
            "solution": "Worked steps.",
            "answer_value": value,
            "answer_unit": "m^3/s" if value else None,
            "answer_expression": None,
            "conclusion": "It diverges.",
        }
    )


def _passing() -> _Client:
    return _Client(_reply(fixture_draft("numeric")), _cold("0.03169"))


def _wrong_number() -> dict[str, Any]:
    draft = copy.deepcopy(fixture_draft("numeric"))
    draft["script"]["steps"][0]["checks"][0]["claimed_value"] = "99.0"
    return draft


def _replies(check: str) -> Sequence[Any]:
    if check == "format":
        return (_reply("not json"), _reply("not json"))
    if check == "numbers":
        return (_reply(_wrong_number()),)
    if check == "near_copy":
        return (_reply(fixture_draft("numeric")),)
    if check == "cold_solve":
        return (_reply(fixture_draft("numeric")), _cold("0.5"))
    return (
        _reply(fixture_draft("conceptual")),
        _cold(),
        _reply({"ideas": [{"id": idea, "present": True} for idea in _GRADED]}),
        _reply({"leaked": True, "confidence": 0.9, "quoted_span": "diverges"}),
    )


async def _existing_near_copy(world: _World) -> None:
    async with world.maker() as db:
        concept = await db.get(Concept, world.concept_id)
        assert concept is not None
        row: Any = await factories.make_problem(db, concept, "p01")
        row.problem_text = str(fixture_draft("numeric")["problem_text"]).replace("3.2", "4.7")
        await db.commit()


@pytest.mark.parametrize("check", ["format", "numbers", "near_copy", "cold_solve", "leak"])
async def test_failed_check_inserts_nothing(world: _World, check: str) -> None:
    if check == "near_copy":
        await _existing_near_copy(world)
    before = await world.counts()

    assert await world.run(_Client(*_replies(check)))

    assert await world.counts() == before
    job = await world.job()
    assert (job.state, job.discard_check, job.result_problem_id) == ("discarded", check, None)
    assert job.llm_cost_usd > 0


async def test_passing_problem_is_inserted_labelled_with_a_usable_script(
    world: _World, excerpt_calls: list[dict[str, Any]]
) -> None:
    client = _passing()

    assert await world.run(client)

    job = await world.job()
    assert (job.state, job.llm_calls) == ("completed", 2)
    async with world.maker() as db:
        problem = await db.get(Problem, job.result_problem_id)
        assert problem is not None
        assert (problem.tier, problem.solution_source) == (2, "generated")
        assert problem.problem_code == f"stages_{world.job_id}"
        provenance: Any = problem.provenance
        assert {key: provenance[key] for key in ("source", "writer", "job_id")} == {
            "source": "generated",
            "writer": "apollo_stages",
            "job_id": world.job_id,
        }
        assert (provenance["model"], provenance["effort"]) == ("gpt-6.2-sol", "high")
        assert provenance["checks"]["kind"] == "numeric"
        script = await load_usable_script(db, problem)
        assert script is not None and script.model == "gpt-6.2-sol"
        offered = await list_problems_for_concept(
            db, concept_id=world.concept_id, search_space_id=world.course_id
        )
        assert [item.database_id for item in offered] == [problem.id]
    (asked,) = excerpt_calls
    assert (asked["course_id"], asked["problem_id"]) == (world.course_id, 0)
    async with world.maker() as db:
        concept = await db.get(Concept, world.concept_id)
        assert concept is not None
        assert str(concept.display_name) in asked["problem_text"]


async def _authored(client: _Client) -> pipeline.Authored:
    async def on_charge(_charge: Charge) -> None:
        return None

    authored = await pipeline.author_problem(
        brief(), difficulty="intro", code="stages_1", on_charge=on_charge, client=client
    )
    assert isinstance(authored, pipeline.Authored)
    return authored


async def _claim(db: AsyncSession, world: _World) -> jobs.ClaimedJob:
    job = await jobs.claim_next(
        db, course_ids=[world.course_id], lease_owner="w1", lease=timedelta(minutes=20)
    )
    assert job is not None
    return job


async def test_script_is_not_stale_when_a_given_is_1e16(world: _World) -> None:
    """JSONB returns 1e16 as an integer, which hashes differently."""
    authored = await _authored(_passing())
    payload = copy.deepcopy(authored.payload)
    payload["given_values"]["N"] = 1e16

    async with world.maker() as db:
        job = await _claim(db, world)
        problem_id = await pipeline.insert_problem(db, job, replace(authored, payload=payload))

    async with world.maker() as db:
        problem = await db.get(Problem, problem_id)
        assert problem is not None
        assert await load_usable_script(db, problem) is not None


async def test_script_insert_failure_leaves_no_problem(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    authored = await _authored(_passing())

    async def broken(*_args: Any, **_kwargs: Any) -> None:
        raise RuntimeError("disk full")

    monkeypatch.setattr(pipeline, "save_script", broken)
    async with world.maker() as db:
        job = await _claim(db, world)
        with pytest.raises(RuntimeError):
            await pipeline.insert_problem(db, job, authored)

    assert await world.counts() == (0, 0)


async def test_lost_lease_inserts_nothing(world: _World) -> None:
    """A retired or reclaimed job cannot add a problem."""
    authored = await _authored(_passing())
    async with world.maker() as db:
        job = await _claim(db, world)
        await jobs.fail_open_jobs(db, course_id=world.course_id, error="course_retired")
        await db.commit()

        assert await pipeline.insert_problem(db, job, authored) is None

    assert await world.counts() == (0, 0)
    assert (await world.job()).state == "failed"


async def test_lost_lease_makes_no_further_call(world: _World) -> None:
    loop = asyncio.get_running_loop()

    async def retire() -> None:
        async with world.maker() as db:
            await jobs.fail_open_jobs(db, course_id=world.course_id, error="course_retired")
            await db.commit()

    class _RetiredDuringTheCall(_Client):
        def _create(self, **kwargs: Any) -> Any:
            asyncio.run_coroutine_threadsafe(retire(), loop).result(30)
            return super()._create(**kwargs)

    client = _RetiredDuringTheCall(_reply(fixture_draft("numeric")))

    assert await world.run(client)

    assert len(client.sent) == 1
    assert await world.counts() == (0, 0)
    job = await world.job()
    assert (job.state, job.last_error, job.llm_calls) == ("failed", "course_retired", 1)


async def test_discard_logs_check_and_reason(
    world: _World, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="apollo.stages.authoring"):
        await world.run(_Client(*_replies("numbers")))

    (line,) = [m for m in caplog.messages if m.startswith("apollo_authoring_discarded ")]
    job = await world.job()
    for part in (
        f"job_id={world.job_id}",
        f"concept_id={world.concept_id}",
        "check=numbers",
        "class=correctness",
        f"reason={job.discard_reason}",
    ):
        assert part in line


async def test_outage_requeues_and_is_not_a_discard(world: _World) -> None:
    assert await world.run(_Client(APITimeoutError()))

    job = await world.job()
    assert (job.state, job.last_error, job.discard_check) == ("queued", "timeout", None)
    assert job.next_attempt_at is not None and job.llm_cost_usd > Decimal("0.3")


async def test_usage_is_kept_when_the_worker_dies_mid_job(world: _World) -> None:
    """Money spent before a crash stays in the ledger."""

    class _Died(BaseException):
        pass

    class _DiesOnTheSecondCall(_Client):
        def _create(self, **kwargs: Any) -> Any:
            if self.sent:
                raise _Died
            return super()._create(**kwargs)

    with pytest.raises(_Died):
        await world.run(_DiesOnTheSecondCall(_reply(fixture_draft("numeric"))))

    job = await world.job()
    assert (job.state, job.llm_calls) == ("processing", 1)
    assert job.llm_cost_usd > 0


async def test_capped_job_makes_no_call_and_is_deferred(
    world: _World, monkeypatch: pytest.MonkeyPatch, excerpt_calls: list[dict[str, Any]]
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", "0")
    client = _Client()

    assert await world.run(client)

    job = await world.job()
    assert (job.state, job.last_error, job.attempt_count) == ("queued", "daily_cap", 0)
    assert client.sent == [] and excerpt_calls == []


async def test_no_listed_course_runs_no_query(
    world: _World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A course listed for authoring alone, not for stages, is off."""
    monkeypatch.delenv(APOLLO_STAGES_ENV_NAMES[1])

    def no_session() -> Any:
        raise AssertionError("no session may be opened")

    assert not await worker.process_next_authoring_job(lease_owner="w1", session_factory=no_session)
    assert (await world.job()).state == "queued"


async def test_an_empty_queue_does_nothing(world: _World) -> None:
    async with world.maker() as db:
        await jobs.fail_open_jobs(db, course_id=world.course_id, error="x")
        await db.commit()

    assert not await world.run(_Client())
