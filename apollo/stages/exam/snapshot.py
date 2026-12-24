"""What an Exam session adds to the session snapshot. Read-only."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.handlers.done import _STALE_CLAIM_AFTER, _stored_grade_payload
from apollo.persistence.models import (
    ProblemAttempt,
    SessionPhase,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.exam.submit import REPORT_KEYS

_LOG = logging.getLogger(__name__)

# The parts of a stored grade that make up the report.
_GRADE_KEYS = ("rubric", "diagnostic_narrative", "coverage")


async def build(
    db: AsyncSession,
    *,
    session: TutoringSession,
    attempt: ProblemAttempt,
    stage_row: StageAttempt,
    messages: Sequence[TutoringMessage],
) -> dict[str, Any]:
    """``exam.state``, plus ``report`` once the attempt is graded."""
    if attempt.result != "graded":
        grading = await grading_is_running(
            db,
            session_id=int(session.id),
            phase=session.phase,  # type: ignore[arg-type]  # untyped column
        )
        return {"exam": {"state": "grading" if grading else "writing"}}
    payload: dict[str, Any] = {"exam": {"state": "graded"}}
    report = await _report(db, session=session, attempt=attempt, stage_row=stage_row)
    if report is not None:
        payload["report"] = report
    return payload


async def grading_is_running(db: AsyncSession, *, session_id: int, phase: str | None) -> bool:
    """A grade that died keeps its claim; a submit may take over one this old, so
    the student has to be shown the writing view and allowed to write. Compared as
    the claim compares it: in SQL, against the application's clock."""
    if phase != SessionPhase.SOLVING.value:
        return False
    cutoff = datetime.now(UTC) - _STALE_CLAIM_AFTER
    stale = await db.scalar(
        select(TutoringSession.id).where(
            TutoringSession.id == session_id,
            TutoringSession.updated_at < cutoff,  # type: ignore[arg-type]  # untyped column
        )
    )
    return stale is None


async def _report(
    db: AsyncSession,
    *,
    session: TutoringSession,
    attempt: ProblemAttempt,
    stage_row: StageAttempt,
) -> dict[str, Any] | None:
    try:
        stored = await _stored_grade_payload(db, sess=session, attempt=attempt)
    except Exception:  # noqa: BLE001 - the snapshot must still load without the report
        _LOG.exception("apollo_exam_snapshot_grade_unreadable attempt_id=%s", attempt.id)
        return None
    if stored is None:
        _LOG.warning("apollo_exam_snapshot_grade_missing attempt_id=%s", attempt.id)
        return None
    report = {key: stored[key] for key in _GRADE_KEYS}
    kept = stage_row.report
    if isinstance(kept, dict):
        report.update({key: kept[key] for key in REPORT_KEYS if key in kept})
    return report
