"""What a session route needs to know about its session's stage."""

from __future__ import annotations

import logging
from collections.abc import Collection
from dataclasses import dataclass
from typing import NoReturn

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem, ProblemAttempt, SessionStatus, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    ProblemWithdrawnError,
    SessionClosedError,
    StageError,
    StagesNotEnabledError,
    WrongStageRouteError,
)
from apollo.stages.model import TEACH_APOLLO
from config.settings import apollo_stages_tables_ready

_LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class StageContext:
    stage: int  # 4 when the current attempt has no stage row
    attempt_id: int | None
    problem_id: int | None
    attempt_result: str | None
    session_status: str
    problem_withdrawn: bool  # the current problem has quarantined_at set
    course_id: int
    concept_id: int | None
    difficulty: str | None


async def load_stage_context(db: AsyncSession, *, session_id: int) -> StageContext:
    """One statement. It selects columns only, so a handler's later row lock
    does not find a stale object in the identity map."""
    # "Current" as the handlers resolve it: newest attempt on the current problem.
    current_attempt_id = (
        select(func.max(ProblemAttempt.id))
        .where(
            ProblemAttempt.session_id == TutoringSession.id,
            ProblemAttempt.problem_id == TutoringSession.current_problem_id,
        )
        .correlate(TutoringSession)
        .scalar_subquery()
    )
    query = (
        select(  # type: ignore[var-annotated]  # the ORM columns are untyped
            StageAttempt.stage,
            ProblemAttempt.id.label("attempt_id"),
            TutoringSession.current_problem_id,
            ProblemAttempt.result,
            TutoringSession.status,
            Problem.quarantined_at,
            TutoringSession.course_id,
            TutoringSession.concept_id,
            ProblemAttempt.difficulty,
        )
        .select_from(TutoringSession)
        .outerjoin(ProblemAttempt, ProblemAttempt.id == current_attempt_id)
        .outerjoin(StageAttempt, StageAttempt.attempt_id == ProblemAttempt.id)
        .outerjoin(Problem, Problem.id == TutoringSession.current_problem_id)
        .where(TutoringSession.id == session_id)
    )
    row = (await db.execute(query)).one()
    return StageContext(
        stage=TEACH_APOLLO if row.stage is None else row.stage,
        attempt_id=row.attempt_id,
        problem_id=row.current_problem_id,
        attempt_result=row.result,
        session_status=row.status,
        problem_withdrawn=row.quarantined_at is not None,
        course_id=row.course_id,
        concept_id=row.concept_id,
        difficulty=row.difficulty,
    )


def refuse(error: StageError, *, session_id: int, stage: int) -> NoReturn:
    _LOG.info(
        "apollo_stage_refused session_id=%s stage=%s code=%s", session_id, stage, error.error_code
    )
    raise error


def refuse_withdrawn(ctx: StageContext, *, session_id: int) -> None:
    """For a Teach Apollo route that leads to a grade."""
    if ctx.problem_withdrawn:
        refuse(ProblemWithdrawnError(), session_id=session_id, stage=ctx.stage)


async def guard_teach_route(
    db: AsyncSession, *, session_id: int, check_withdrawn: bool
) -> StageContext | None:
    """The guard of a Teach Apollo route. ``None``, without a query, while the
    latch is off. The course list plays no part."""
    if not apollo_stages_tables_ready():
        return None
    ctx = await load_stage_context(db, session_id=session_id)
    if ctx.stage != TEACH_APOLLO:
        refuse(WrongStageRouteError(), session_id=session_id, stage=ctx.stage)
    if check_withdrawn:
        refuse_withdrawn(ctx, session_id=session_id)
    return ctx


async def require_stage_session(
    db: AsyncSession, *, session_id: int, stages: Collection[int], write: bool
) -> StageContext:
    """The guard of a stage route. Ownership and membership are the route's
    ``require_session_owner``."""
    # The stage routers are mounted whether or not the stage tables exist.
    if not apollo_stages_tables_ready():
        raise StagesNotEnabledError()
    ctx = await load_stage_context(db, session_id=session_id)
    if ctx.stage not in stages:
        refuse(WrongStageRouteError(), session_id=session_id, stage=ctx.stage)
    if write:
        if ctx.session_status != SessionStatus.active.value:
            refuse(SessionClosedError(), session_id=session_id, stage=ctx.stage)
        if ctx.problem_withdrawn:
            refuse(ProblemWithdrawnError(), session_id=session_id, stage=ctx.stage)
    return ctx
