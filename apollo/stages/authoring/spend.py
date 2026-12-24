"""What authoring may still spend today, and whether a claimed job may run."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import ScalarResult, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.stage_models import ProblemAuthoringJob as Job
from apollo.stages.authoring.jobs import ClaimedJob
from config import models
from config.settings import apollo_stages_authoring_daily_usd_cap

BlockReason = Literal["daily_cap", "concept_paused"]

_INPUT_ALLOWANCE_TOKENS = 30_000
# The writer and its one repair, then one call for each paid check.
_JOB_CALLS = ("problem_writer", "problem_writer", "cold_solve", "idea_compare", "leak_judge")
_DISCARDS_TO_PAUSE = 3


def worst_case_call_usd(purpose: str) -> Decimal:
    """A call that fills its completion cap on a large prompt, none of it cached."""
    model, _, max_tokens, _ = models.STAGE_CALLS[purpose]
    input_price, _, output_price = models.STAGE_MODEL_PRICES_USD_PER_MTOK[model]
    return (_INPUT_ALLOWANCE_TOKENS * input_price + max_tokens * output_price) / 1_000_000


def worst_case_job() -> tuple[Decimal, float]:
    """The most one job can cost in USD, and the seconds its calls may take."""
    usd = sum((worst_case_call_usd(purpose) for purpose in _JOB_CALLS), Decimal(0))
    return usd, sum(models.STAGE_CALLS[purpose][3] for purpose in _JOB_CALLS)


def _utc_midnight(now: datetime) -> datetime:
    return datetime.combine(now.astimezone(UTC).date(), time(0), UTC)


def _since_midnight(column: Any, now: datetime) -> Any:
    # Any: the stubs type a comparison of a datetime column as a plain bool.
    return column >= _utc_midnight(now)


def next_utc_midnight(now: datetime) -> datetime:
    return _utc_midnight(now) + timedelta(days=1)


async def spent_today(db: AsyncSession, course_id: int, now: datetime) -> Decimal:
    """Cost on the course's jobs touched since UTC midnight."""
    total = await db.scalar(
        select(func.coalesce(func.sum(Job.llm_cost_usd), 0)).where(
            Job.course_id == course_id, _since_midnight(Job.updated_at, now)
        )
    )
    return Decimal(total or 0)


async def _concept_paused(db: AsyncSession, job: ClaimedJob, now: datetime) -> bool:
    """Whether the concept's last finished problems today were all thrown away."""
    last: ScalarResult[str] = await db.scalars(
        select(Job.state)
        .where(
            Job.course_id == job.course_id,
            Job.concept_id == job.concept_id,
            Job.state.in_(("completed", "discarded")),
            _since_midnight(Job.finished_at, now),
        )
        .order_by(Job.finished_at.desc(), Job.id.desc())
        .limit(_DISCARDS_TO_PAUSE)
    )
    return list(last) == ["discarded"] * _DISCARDS_TO_PAUSE


async def block_reason(db: AsyncSession, job: ClaimedJob, now: datetime) -> BlockReason | None:
    """Why the claimed job must not make a call today, or ``None``."""
    in_flight = await db.scalar(
        select(func.count(Job.id)).where(
            Job.course_id == job.course_id,
            Job.id != job.id,
            Job.state == "processing",
            cast(Any, Job.lease_expires_at) > now,
        )
    )
    reserved = ((in_flight or 0) + 1) * worst_case_job()[0]
    spent = await spent_today(db, job.course_id, now)
    if spent + reserved > apollo_stages_authoring_daily_usd_cap():
        return "daily_cap"
    if await _concept_paused(db, job, now):
        return "concept_paused"
    return None
