"""Submitting an Exam: what the done route runs for a stage 5 session."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.errors import EmptyAttemptError
from apollo.handlers.done import handle_done
from apollo.persistence.models import SessionStatus
from apollo.persistence.neo4j_client import Neo4jClient
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    ProblemAlreadyPracticedError,
    ProblemWithdrawnError,
    SessionClosedError,
    StageError,
)
from apollo.stages.guards import StageContext, refuse
from apollo.stages.model import EXAM
from apollo.stages.number_note import NOTE_KEY
from apollo.stages.replay import replay_stored_grade

_LOG = logging.getLogger(__name__)

# The parts of a first grade's response that a replay cannot rebuild.
REPORT_KEYS = ("topics", "feedback", NOTE_KEY)


class EmptyExamError(StageError):
    """``empty_attempt`` in Exam words; the Teach Apollo handler's text is fixed."""

    error_code = "empty_attempt"
    message = "There's nothing to grade yet. Write your explanation first, then submit."


async def handle_exam_done(
    db: AsyncSession,
    *,
    neo: Neo4jClient | None,
    session_id: int,
    user_id: str,
    ctx: StageContext,
) -> dict[str, Any]:
    """Grade the Exam, or replay its grade. A graded attempt is never refused."""
    graded = ctx.attempt_result == "graded"
    if not graded:
        if ctx.session_status != SessionStatus.active.value:
            refuse(SessionClosedError(), session_id=session_id, stage=ctx.stage)
        if ctx.problem_withdrawn:
            refuse(ProblemWithdrawnError(), session_id=session_id, stage=ctx.stage)
        if ctx.practised_elsewhere:
            refuse(ProblemAlreadyPracticedError(), session_id=session_id, stage=ctx.stage)

    if graded and ctx.problem_withdrawn:
        assert ctx.attempt_id is not None  # a result is read from an attempt
        payload = await replay_stored_grade(db, session_id=session_id, attempt_id=ctx.attempt_id)
    else:
        try:
            payload = await handle_done(db=db, neo=neo, session_id=session_id, stage=EXAM)
        except EmptyAttemptError:
            refuse(EmptyExamError(), session_id=session_id, stage=ctx.stage)

    # The payload, not ctx: another submit may have graded since ctx was read.
    if payload.get("already_graded"):
        report = await db.scalar(
            select(StageAttempt.report).where(StageAttempt.attempt_id == ctx.attempt_id)
        )
        _LOG.info(
            "apollo_exam_replayed session_id=%s attempt_id=%s with_report=%s",
            session_id,
            ctx.attempt_id,
            isinstance(report, dict),
        )
        return {**payload, **report} if isinstance(report, dict) else payload

    _LOG.info("apollo_exam_graded session_id=%s attempt_id=%s", session_id, ctx.attempt_id)
    await _store_report(db, attempt_id=ctx.attempt_id, payload=payload)
    return payload


async def _store_report(
    db: AsyncSession, *, attempt_id: int | None, payload: dict[str, Any]
) -> None:
    report = {key: payload[key] for key in REPORT_KEYS if key in payload}
    if not report:
        return
    try:
        await db.execute(
            update(StageAttempt)
            .where(StageAttempt.attempt_id == attempt_id, StageAttempt.report.is_(None))
            .values(report=report)
        )
        await db.commit()
    except Exception:  # noqa: BLE001 - the grade is committed; its response must not change
        await db.rollback()
        _LOG.exception("apollo_exam_report_not_stored attempt_id=%s", attempt_id)
