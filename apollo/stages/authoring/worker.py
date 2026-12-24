"""One authoring job: claim it, write and check a problem, record how it ended.

No database session is open during a model call.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any

from apollo.stages.authoring import jobs, spend
from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.pipeline import (
    AuthoringOutage,
    Discard,
    author_problem,
    insert_problem,
)
from apollo.stages.authoring.topup import SessionFactory
from apollo.stages.authoring.writer import ConceptBrief, load_brief
from apollo.stages.script_writer import gather_excerpts
from config.settings import (
    apollo_stages_authoring_course_ids,
    apollo_stages_authoring_enabled_for_course,
)
from database.session import get_async_session

_LOG = logging.getLogger(__name__)

# Beside the model calls: retrieval, SymPy and the database.
_SLACK_S = 300
_LEASE_MARGIN_S = 120


class LeaseLost(Exception):
    """The job was reclaimed, or its course retired, while this worker held it."""


def job_time_limit() -> float:
    """Seconds one job may run before the worker abandons it."""
    return spend.worst_case_job()[1] + _SLACK_S


def _query(brief: ConceptBrief) -> str:
    return " ".join((brief.concept_name, brief.description, *brief.symbol_meanings.values()))


async def process_next_authoring_job(
    *,
    lease_owner: str,
    session_factory: SessionFactory = get_async_session,
    client: Any | None = None,
) -> bool:
    """Whether there was a job to work on."""
    courses = {
        course_id
        for course_id in apollo_stages_authoring_course_ids()
        if apollo_stages_authoring_enabled_for_course(course_id)
    }
    if not courses:
        return False
    async with session_factory() as db:
        job = await jobs.claim_next(
            db,
            course_ids=courses,
            lease_owner=lease_owner,
            lease=timedelta(seconds=job_time_limit() + _LEASE_MARGIN_S),
        )
        if job is None:
            return False
        now = datetime.now(UTC)
        reason = await spend.block_reason(db, job, now)
        if reason is not None:
            await jobs.defer(db, job, until=spend.next_utc_midnight(now), reason=reason)
            await db.commit()
            return True
        brief = await load_brief(
            db, course_id=job.course_id, concept_id=job.concept_id, difficulty=job.difficulty
        )
        excerpts = await gather_excerpts(
            db, course_id=job.course_id, problem_id=0, problem_text=_query(brief)
        )

    async def on_charge(charge: Charge) -> None:
        # Committed at once, so money spent before a crash stays in the ledger.
        async with session_factory() as db:
            held = await jobs.add_usage(
                db,
                job,
                tokens_in=charge.tokens_in,
                tokens_out=charge.tokens_out,
                cost_usd=charge.cost_usd,
                model=charge.model,
            )
            await db.commit()
        if not held:
            raise LeaseLost

    try:
        outcome = await author_problem(
            brief,
            difficulty=job.difficulty,
            code=f"stages_{job.id}",
            excerpts=excerpts,
            on_charge=on_charge,
            client=client,
        )
    except LeaseLost:
        _LOG.warning("apollo_authoring_lease_lost job_id=%s", job.id)
        return True
    except AuthoringOutage as outage:
        async with session_factory() as db:
            await jobs.retry_or_fail(db, job, error=outage.kind)
            await db.commit()
        return True
    async with session_factory() as db:
        if isinstance(outcome, Discard):
            await jobs.discard(db, job, check=outcome.check, reason=outcome.reason)
            await db.commit()
        else:
            await insert_problem(db, job, outcome)
    return True
