"""The authoring queue: enqueue, claim with a lease, and the guarded updates after it.

Every function takes an owner session and leaves the commit to the caller,
except ``claim_next``, which commits so that the claim is visible to others.
A student request reaches this module: no model call and no SymPy.
"""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, cast

from sqlalchemy import CursorResult, Result, and_, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.stage_models import ProblemAuthoringJob as Job
from apollo.schemas.problem import Difficulty

_LOG = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
_RETRY_DELAY = timedelta(minutes=5)
_OPEN_STATES = ("queued", "processing")


@dataclass(frozen=True)
class ClaimedJob:
    id: int
    course_id: int
    concept_id: int
    difficulty: Difficulty
    attempt_count: int
    lease_owner: str


async def enqueue(
    db: AsyncSession, *, course_id: int, concept_id: int, difficulty: str, slots: int
) -> int:
    """Queue slots ``0..slots-1``; how many were not already open."""
    if slots <= 0:
        return 0
    rows = [
        {
            "course_id": course_id,
            "concept_id": concept_id,
            "difficulty": difficulty,
            "kind": "problem",
            "slot": slot,
        }
        for slot in range(slots)
    ]
    # No conflict target: one with bind parameters stops matching the partial
    # index once the plan turns generic.
    result: Result[Any] = await db.execute(
        insert(Job).values(rows).on_conflict_do_nothing().returning(Job.id)
    )
    inserted = len(result.all())
    _LOG.info(
        "apollo_authoring_enqueued course_id=%s concept_id=%s difficulty=%s slots=%d inserted=%d",
        course_id,
        concept_id,
        difficulty,
        slots,
        inserted,
    )
    return inserted


async def claim_next(
    db: AsyncSession,
    *,
    course_ids: Collection[int],
    lease_owner: str,
    lease: timedelta,
    now: datetime | None = None,
) -> ClaimedJob | None:
    """The oldest due problem job of the listed courses, now leased to ``lease_owner``.

    Commits. A job whose lease ran out on its last attempt is failed here.
    """
    now = now or datetime.now(UTC)
    # cast: the stubs type a comparison of a datetime column as a plain bool.
    due = and_(
        Job.state == "queued",
        or_(Job.next_attempt_at.is_(None), cast(Any, Job.next_attempt_at) <= now),
    )
    abandoned = and_(Job.state == "processing", cast(Any, Job.lease_expires_at) < now)
    oldest = (
        select(Job.id, Job.course_id, Job.concept_id, Job.difficulty, Job.state, Job.attempt_count)
        .where(Job.kind == "problem", Job.course_id.in_(course_ids), or_(due, abandoned))
        .order_by(Job.created_at, Job.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    while (row := (await db.execute(oldest)).first()) is not None:
        if row.state == "processing" and row.attempt_count >= MAX_ATTEMPTS:
            await _update(db, row.id, **_ended("failed", now), last_error="lease_expired")
            _LOG.warning(
                "apollo_authoring_failed job_id=%s attempts=%d error=lease_expired",
                row.id,
                row.attempt_count,
            )
            continue
        attempt = row.attempt_count + 1
        await _update(
            db,
            row.id,
            state="processing",
            lease_owner=lease_owner,
            lease_expires_at=now + lease,
            attempt_count=attempt,
            updated_at=now,
        )
        await db.commit()
        _LOG.info(
            "apollo_authoring_claimed job_id=%s course_id=%s concept_id=%s difficulty=%s "
            "attempt=%d",
            row.id,
            row.course_id,
            row.concept_id,
            row.difficulty,
            attempt,
        )
        return ClaimedJob(
            row.id, row.course_id, row.concept_id, row.difficulty, attempt, lease_owner
        )
    await db.commit()
    return None


async def complete(
    db: AsyncSession, job: ClaimedJob, *, result_problem_id: int | None, model: str
) -> bool:
    """Whether this owner still held the job and it is now completed."""
    held = await _update_held(
        db,
        job,
        **_ended("completed", datetime.now(UTC)),
        result_problem_id=result_problem_id,
        model=model,
    )
    _LOG.info(
        "apollo_authoring_completed job_id=%s problem_id=%s held=%s",
        job.id,
        result_problem_id,
        held,
    )
    return held


def discard_class(check: str) -> str:
    """Whether a discard is about the reply's shape or about its being right."""
    return "format" if check == "format" else "correctness"


async def discard(db: AsyncSession, job: ClaimedJob, *, check: str, reason: str) -> bool:
    """A problem was written and failed ``check``; the job is over."""
    held = await _update_held(
        db,
        job,
        **_ended("discarded", datetime.now(UTC)),
        discard_check=check,
        discard_reason=reason,
    )
    _LOG.info(
        "apollo_authoring_discarded job_id=%s concept_id=%s held=%s check=%s class=%s reason=%s",
        job.id,
        job.concept_id,
        held,
        check,
        discard_class(check),
        reason,
    )
    return held


async def retry_or_fail(db: AsyncSession, job: ClaimedJob, *, error: str) -> bool:
    """Queue the job again later, or fail it after ``MAX_ATTEMPTS``."""
    now = datetime.now(UTC)
    if job.attempt_count >= MAX_ATTEMPTS:
        state, values = "failed", _ended("failed", now)
    else:
        delay = _RETRY_DELAY * 2 ** (job.attempt_count - 1)
        state, values = "queued", _requeued(now, now + delay)
    held = await _update_held(db, job, **values, last_error=error)
    _LOG.warning(
        "apollo_authoring_%s job_id=%s attempts=%d held=%s error=%s",
        "failed" if state == "failed" else "retry",
        job.id,
        job.attempt_count,
        held,
        error,
    )
    return held


async def defer(db: AsyncSession, job: ClaimedJob, *, until: datetime, reason: str) -> bool:
    """Queue the job again without counting the attempt: nothing was tried."""
    held = await _update_held(
        db,
        job,
        **_requeued(datetime.now(UTC), until),
        attempt_count=Job.attempt_count - 1,
        last_error=reason,
    )
    _LOG.info(
        "apollo_authoring_deferred job_id=%s course_id=%s concept_id=%s held=%s reason=%s until=%s",
        job.id,
        job.course_id,
        job.concept_id,
        held,
        reason,
        until.isoformat(),
    )
    return held


async def add_usage(
    db: AsyncSession,
    job: ClaimedJob,
    *,
    tokens_in: int,
    tokens_out: int,
    cost_usd: Decimal,
    model: str,
) -> bool:
    """Record one paid call, whoever holds the job; whether this owner still does."""
    result: Result[Any] = await db.execute(
        update(Job)
        .where(Job.id == job.id)
        .values(
            llm_calls=Job.llm_calls + 1,
            llm_tokens_in=Job.llm_tokens_in + tokens_in,
            llm_tokens_out=Job.llm_tokens_out + tokens_out,
            llm_cost_usd=Job.llm_cost_usd + cost_usd,
            model=model,
            updated_at=datetime.now(UTC),
        )
        .returning(Job.state, Job.lease_owner)
        .execution_options(synchronize_session=False)
    )
    row = result.first()
    return row is not None and (row.state, row.lease_owner) == ("processing", job.lease_owner)


async def fail_open_jobs(db: AsyncSession, *, course_id: int, error: str) -> int:
    """Fail every queued or running job of the course; their owners can no longer finish."""
    failed = await _execute(
        db,
        update(Job)
        .where(Job.course_id == course_id, Job.state.in_(_OPEN_STATES))
        .values(**_ended("failed", datetime.now(UTC)), last_error=error),
    )
    _LOG.info("apollo_authoring_failed course_id=%s jobs=%d error=%s", course_id, failed, error)
    return failed


def _ended(state: str, now: datetime) -> dict[str, Any]:
    return {
        "state": state,
        "finished_at": now,
        "updated_at": now,
        "lease_owner": None,
        "lease_expires_at": None,
    }


def _requeued(now: datetime, until: datetime) -> dict[str, Any]:
    return {
        "state": "queued",
        "next_attempt_at": until,
        "updated_at": now,
        "lease_owner": None,
        "lease_expires_at": None,
    }


async def _execute(db: AsyncSession, statement: Any) -> int:
    """Run a Core update; how many rows it changed."""
    result = await db.execute(statement.execution_options(synchronize_session=False))
    return cast("CursorResult[Any]", result).rowcount


async def _update(db: AsyncSession, job_id: int, **values: Any) -> None:
    await _execute(db, update(Job).where(Job.id == job_id).values(**values))


async def _update_held(db: AsyncSession, job: ClaimedJob, **values: Any) -> bool:
    """Apply ``values`` only while ``job``'s owner still holds it."""
    changed = await _execute(
        db,
        update(Job)
        .where(Job.id == job.id, Job.state == "processing", Job.lease_owner == job.lease_owner)
        .values(**values),
    )
    return changed == 1
