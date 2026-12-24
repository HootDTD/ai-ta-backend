"""The authoring queue and spend ledger on Postgres: rows, locks and leases."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import cast

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Concept
from apollo.persistence.stage_models import ProblemAuthoringJob
from apollo.stages.authoring import jobs, spend
from apollo.stages.tests import factories
from database.models import Course

_LEASE = timedelta(minutes=20)


async def _concept(db: AsyncSession) -> tuple[int, int]:
    course = await factories.make_course(db)
    concept = await factories.make_concept(db, int(course.id))
    return int(course.id), int(concept.id)


async def _queue(
    db: AsyncSession, course_id: int, concept_id: int, slots: int = 1, difficulty: str = "intro"
) -> int:
    return await jobs.enqueue(
        db, course_id=course_id, concept_id=concept_id, difficulty=difficulty, slots=slots
    )


async def _claim(
    db: AsyncSession, course_id: int, owner: str = "w1", now: datetime | None = None
) -> jobs.ClaimedJob | None:
    return await jobs.claim_next(
        db, course_ids=[course_id], lease_owner=owner, lease=_LEASE, now=now
    )


async def _claimed(
    db: AsyncSession, course_id: int, owner: str = "w1", now: datetime | None = None
) -> jobs.ClaimedJob:
    job = await _claim(db, course_id, owner, now)
    assert job is not None
    return job


async def _rows(db: AsyncSession, course_id: int) -> list[ProblemAuthoringJob]:
    result = await db.scalars(
        select(ProblemAuthoringJob)
        .where(ProblemAuthoringJob.course_id == course_id)
        .order_by(ProblemAuthoringJob.id)
        .execution_options(populate_existing=True)
    )
    return list(result)


async def _row(db: AsyncSession, job: jobs.ClaimedJob) -> ProblemAuthoringJob:
    return next(row for row in await _rows(db, job.course_id) if row.id == job.id)


async def test_enqueue_dedupes_open_slot_eight_times_on_one_connection(
    db_session: AsyncSession,
) -> None:
    """A conflict target would stop matching the partial index after five runs."""
    course_id, concept_id = await _concept(db_session)

    inserted = [await _queue(db_session, course_id, concept_id, slots=2) for _ in range(8)]

    assert inserted == [2, 0, 0, 0, 0, 0, 0, 0]
    assert [(row.slot, row.state, row.kind) for row in await _rows(db_session, course_id)] == [
        (0, "queued", "problem"),
        (1, "queued", "problem"),
    ]


async def test_two_concurrent_claimers_get_different_jobs(pg_committing_sessions) -> None:
    """A job another worker is claiming is skipped, not waited for."""
    maker, slug_prefix = pg_committing_sessions
    async with maker() as db:
        course = Course(name="queue", slug=f"{slug_prefix}-queue", subject_name="Test")
        db.add(course)
        await db.flush()
        course_id = int(course.id)
        concept = await factories.make_concept(db, course_id)
        await _queue(db, course_id, int(concept.id), slots=3)
        await db.commit()
        first_id = (await _rows(db, course_id))[0].id

    async with maker() as holder, maker() as other:
        await holder.execute(
            select(ProblemAuthoringJob.id)
            .where(ProblemAuthoringJob.id == first_id)
            .with_for_update()
        )
        skipped_past = await asyncio.wait_for(_claimed(other, course_id), 5)

    async with maker() as one, maker() as two:
        pair = await asyncio.gather(_claimed(one, course_id, "w2"), _claimed(two, course_id, "w3"))

    assert skipped_past.id != first_id
    assert len({skipped_past.id, *(job.id for job in pair)}) == 3


async def test_expired_lease_is_reclaimed_and_the_old_owner_can_no_longer_finish(
    db_session: AsyncSession,
) -> None:
    """A dead worker's job runs again, and its late writes change nothing."""
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id)
    old = await _claimed(db_session, course_id, "old")
    now = datetime.now(UTC)
    assert await _claim(db_session, course_id, "new", now) is None

    new = await _claimed(db_session, course_id, "new", now + _LEASE + timedelta(seconds=1))

    assert (new.id, new.attempt_count, new.lease_owner) == (old.id, 2, "new")
    assert not await jobs.complete(db_session, old, result_problem_id=None, model="m")
    assert not await jobs.discard(db_session, old, check="format", reason="r")
    assert not await jobs.retry_or_fail(db_session, old, error="boom")
    assert not await jobs.defer(db_session, old, until=now, reason="daily_cap")
    row = await _row(db_session, new)
    assert (row.state, row.lease_owner, row.attempt_count) == ("processing", "new", 2)
    assert await jobs.discard(db_session, new, check="leak", reason="answer in text")
    row = await _row(db_session, new)
    assert (row.state, row.discard_check, row.discard_reason, row.lease_owner) == (
        "discarded",
        "leak",
        "answer in text",
        None,
    )
    assert row.finished_at is not None and row.lease_expires_at is None


async def test_job_at_max_attempts_fails_instead_of_running_again(
    db_session: AsyncSession,
) -> None:
    """A job that keeps killing its worker stops, and the next one still runs."""
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id, slots=2)
    now = datetime.now(UTC)
    for attempt in range(jobs.MAX_ATTEMPTS):
        job = await _claimed(db_session, course_id, now=now + attempt * 2 * _LEASE)
    later = now + jobs.MAX_ATTEMPTS * 2 * _LEASE

    following = await _claimed(db_session, course_id, now=later)

    assert following.id != job.id and following.attempt_count == 1
    row = await _row(db_session, job)
    assert (row.state, row.last_error, row.attempt_count) == (
        "failed",
        "lease_expired",
        jobs.MAX_ATTEMPTS,
    )
    assert row.finished_at is not None and row.lease_owner is None


async def test_errors_are_retried_later_each_time_until_the_job_fails(
    db_session: AsyncSession,
) -> None:
    """An outage is retried with a growing delay, a bounded number of times."""
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id)
    now = datetime.now(UTC)
    delays = []
    for _ in range(jobs.MAX_ATTEMPTS - 1):
        job = await _claimed(db_session, course_id, now=now)
        assert await jobs.retry_or_fail(db_session, job, error="timeout")
        row = await _row(db_session, job)
        assert (row.state, row.last_error, row.lease_owner) == ("queued", "timeout", None)
        assert row.next_attempt_at is not None
        delays.append(row.next_attempt_at - row.updated_at)
        now = cast(datetime, row.next_attempt_at)
    job = await _claimed(db_session, course_id, now=now)

    assert await jobs.retry_or_fail(db_session, job, error="timeout")

    row = await _row(db_session, job)
    assert row.state == "failed" and row.finished_at is not None
    assert delays == sorted(set(delays)) and delays[0] > timedelta(0)


async def test_completed_job_records_its_problem_and_model(db_session: AsyncSession) -> None:
    course_id, concept_id = await _concept(db_session)
    concept = await db_session.get(Concept, concept_id)
    assert concept is not None
    problem = await factories.make_problem(db_session, concept)
    await _queue(db_session, course_id, concept_id)
    job = await _claimed(db_session, course_id)

    assert await jobs.complete(db_session, job, result_problem_id=int(problem.id), model="sol")

    row = await _row(db_session, job)
    assert (row.state, row.result_problem_id, row.model) == ("completed", problem.id, "sol")
    assert row.finished_at is not None and row.lease_owner is None


async def test_claim_ignores_courses_not_listed_and_jobs_not_due(
    db_session: AsyncSession,
) -> None:
    course_id, concept_id = await _concept(db_session)
    other_id, other_concept = await _concept(db_session)
    await _queue(db_session, other_id, other_concept)
    await _queue(db_session, course_id, concept_id)
    now = datetime.now(UTC)
    job = await _claimed(db_session, course_id, now=now)
    assert await jobs.defer(db_session, job, until=now + timedelta(hours=1), reason="daily_cap")

    assert await _claim(db_session, course_id, now=now) is None
    assert [row.state for row in await _rows(db_session, other_id)] == ["queued"]
    assert (await _claimed(db_session, course_id, now=now + timedelta(hours=1))).id == job.id


async def test_usage_is_recorded_after_the_lease_is_lost_and_says_so(
    db_session: AsyncSession,
) -> None:
    """Money already spent reaches the ledger whoever holds the job now."""
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id)
    old = await _claimed(db_session, course_id, "old")

    async def use(job: jobs.ClaimedJob) -> bool:
        return await jobs.add_usage(
            db_session, job, tokens_in=10, tokens_out=4, cost_usd=Decimal("0.25"), model="sol"
        )

    assert await use(old)
    await _claimed(db_session, course_id, "new", datetime.now(UTC) + _LEASE * 2)
    assert not await use(old)

    row = await _row(db_session, old)
    assert (row.llm_calls, row.llm_tokens_in, row.llm_tokens_out, row.llm_cost_usd) == (
        2,
        20,
        8,
        Decimal("0.50"),
    )
    assert (row.model, row.lease_owner) == ("sol", "new")


async def test_fail_open_jobs_fails_queued_and_processing_jobs_of_that_course_only(
    db_session: AsyncSession,
) -> None:
    course_id, concept_id = await _concept(db_session)
    other_id, other_concept = await _concept(db_session)
    await _queue(db_session, course_id, concept_id, slots=3)
    await _queue(db_session, other_id, other_concept)
    done = await _claimed(db_session, course_id)
    assert await jobs.discard(db_session, done, check="format", reason="r")
    running = await _claimed(db_session, course_id)

    failed = await jobs.fail_open_jobs(db_session, course_id=course_id, error="course_retired")

    assert failed == 2
    assert not await jobs.complete(db_session, running, result_problem_id=None, model="m")
    rows = await _rows(db_session, course_id)
    assert sorted((row.state, row.last_error) for row in rows) == [
        ("discarded", None),
        ("failed", "course_retired"),
        ("failed", "course_retired"),
    ]
    assert all(row.finished_at is not None and row.lease_owner is None for row in rows)
    assert [row.state for row in await _rows(db_session, other_id)] == ["queued"]


async def _spend(db: AsyncSession, job: jobs.ClaimedJob, cost: str) -> None:
    await jobs.add_usage(db, job, tokens_in=1, tokens_out=1, cost_usd=Decimal(cost), model="m")


async def test_daily_cap_defers_to_next_utc_midnight_without_counting_an_attempt(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id)
    job = await _claimed(db_session, course_id)
    reserve = spend.worst_case_job()[0]
    now = datetime.now(UTC)
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", str(reserve))
    assert await spend.block_reason(db_session, job, now) is None
    await _spend(db_session, job, "0.01")

    reason = await spend.block_reason(db_session, job, now)

    assert reason == "daily_cap"
    until = spend.next_utc_midnight(now)
    assert await jobs.defer(db_session, job, until=until, reason=reason)
    row = await _row(db_session, job)
    assert (row.state, row.attempt_count, row.last_error, row.next_attempt_at) == (
        "queued",
        0,
        "daily_cap",
        until,
    )
    assert row.finished_at is None and row.lease_owner is None
    assert await _claim(db_session, course_id, now=until - timedelta(seconds=1)) is None


async def test_spend_of_an_earlier_day_does_not_count(db_session: AsyncSession) -> None:
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id)
    job = await _claimed(db_session, course_id)
    await _spend(db_session, job, "1.25")
    now = datetime.now(UTC)

    assert await spend.spent_today(db_session, course_id, now) == Decimal("1.25")
    assert await spend.spent_today(db_session, course_id, now + timedelta(days=1)) == 0


async def test_cap_counts_other_jobs_in_flight_at_worst_case(
    db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Two running jobs cannot both count on the same remaining money."""
    course_id, concept_id = await _concept(db_session)
    await _queue(db_session, course_id, concept_id, slots=2)
    await _claimed(db_session, course_id, "w1")
    job = await _claimed(db_session, course_id, "w2")
    reserve = spend.worst_case_job()[0]
    now = datetime.now(UTC)

    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", str(reserve * 2))
    assert await spend.block_reason(db_session, job, now) is None
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", str(reserve * 2 - Decimal("0.01")))
    assert await spend.block_reason(db_session, job, now) == "daily_cap"
    # A lease that has run out is nobody's spend any more.
    assert await spend.block_reason(db_session, job, now + _LEASE * 2) is None


async def _finish(db: AsyncSession, course_id: int, concept_id: int, *outcomes: str) -> None:
    for outcome in outcomes:
        await _queue(db, course_id, concept_id)
        job = await _claimed(db, course_id)
        if outcome == "completed":
            assert await jobs.complete(db, job, result_problem_id=None, model="m")
        elif outcome == "failed":
            assert await jobs.fail_open_jobs(db, course_id=course_id, error="boom")
        elif outcome == "deferred":
            later = datetime.now(UTC) + timedelta(days=9)
            assert await jobs.defer(db, job, until=later, reason="daily_cap")
        else:
            assert await jobs.discard(db, job, check=outcome, reason="r")


async def _next_job(db: AsyncSession, course_id: int, concept_id: int) -> jobs.ClaimedJob:
    await _queue(db, course_id, concept_id, difficulty="hard")
    return await _claimed(db, course_id, "next")


async def test_three_discards_in_a_row_pause_the_concept_until_tomorrow(
    db_session: AsyncSession,
) -> None:
    """Every check counts, and failed or deferred jobs do not break the run."""
    course_id, concept_id = await _concept(db_session)
    await _finish(db_session, course_id, concept_id, "format", "numbers", "failed", "leak")
    job = await _next_job(db_session, course_id, concept_id)
    now = datetime.now(UTC)

    assert await spend.block_reason(db_session, job, now) == "concept_paused"
    assert await spend.block_reason(db_session, job, now + timedelta(days=1)) is None
    other = await factories.make_concept(db_session, course_id)
    assert await jobs.defer(db_session, job, until=now + timedelta(days=1), reason="x")
    assert (
        await spend.block_reason(
            db_session, await _next_job(db_session, course_id, int(other.id)), now
        )
        is None
    )


async def test_a_completed_job_breaks_the_discard_run(db_session: AsyncSession) -> None:
    course_id, concept_id = await _concept(db_session)
    await _finish(db_session, course_id, concept_id, "leak", "leak", "completed", "leak", "leak")
    job = await _next_job(db_session, course_id, concept_id)

    assert await spend.block_reason(db_session, job, datetime.now(UTC)) is None
