"""Writing an Exam answer: one student row per message, and nothing replies."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.errors import SessionFrozenError
from apollo.persistence.models import (
    SessionStatus,
    TutoringMessage,
    TutoringSession,
)
from apollo.stages.errors import (
    EmptyMessageError,
    MessageTooLongError,
    ProblemAlreadyPracticedError,
    ProblemWithdrawnError,
    SessionClosedError,
    StagesNotEnabledError,
)
from apollo.stages.exam.snapshot import grading_is_running
from apollo.stages.guards import refuse, require_stage_session
from apollo.stages.model import EXAM
from config.settings import apollo_stages_tables_ready
from indexing.text_sanitization import strip_nul

_LOG = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 8_000
MAX_ATTEMPT_CHARS = 24_000


async def accept_exam_message(db: AsyncSession, *, session_id: int, message: str) -> dict[str, Any]:
    """Store ``message`` and commit, or refuse and write nothing."""
    if not apollo_stages_tables_ready():
        raise StagesNotEnabledError()
    # Postgres stores neither a NUL nor an unpaired surrogate.
    message = strip_nul(message).encode("utf-8", "ignore").decode("utf-8")
    if not message.strip():
        raise EmptyMessageError()
    if len(message) > MAX_MESSAGE_CHARS:
        raise MessageTooLongError()

    # The lock comes first: a submit's grading claim then waits for this row, or
    # is already committed when the next statement reads. The session row is
    # never updated, because a stale claim is recognised by its ``updated_at``.
    phase: str | None = (
        await db.execute(
            select(TutoringSession.phase).where(TutoringSession.id == session_id).with_for_update()
        )
    ).scalar_one()
    # write=False: it would answer problem_withdrawn before session_frozen.
    ctx = await require_stage_session(db, session_id=session_id, stages=(EXAM,), write=False)
    if ctx.session_status != SessionStatus.active.value:
        refuse(SessionClosedError(), session_id=session_id, stage=ctx.stage)
    if ctx.attempt_result is not None or await grading_is_running(
        db, session_id=session_id, phase=phase
    ):
        raise SessionFrozenError(session_id=str(session_id))
    if ctx.problem_withdrawn:
        refuse(ProblemWithdrawnError(), session_id=session_id, stage=ctx.stage)
    if ctx.practised_elsewhere:
        refuse(ProblemAlreadyPracticedError(), session_id=session_id, stage=ctx.stage)

    this_answer = func.sum(func.length(TutoringMessage.content)).filter(
        TutoringMessage.attempt_id == ctx.attempt_id, TutoringMessage.role == "student"
    )
    totals = (  # type: ignore[var-annotated]  # the ORM columns are untyped
        await db.execute(
            select(
                func.max(TutoringMessage.turn_index).label("last_turn"),
                this_answer.label("stored_chars"),
            ).where(TutoringMessage.session_id == session_id)
        )
    ).one()
    if (totals.stored_chars or 0) + len(message) > MAX_ATTEMPT_CHARS:
        refuse(
            MessageTooLongError(
                message="Your whole answer is too long. The limit is 24,000 characters in total."
            ),
            session_id=session_id,
            stage=ctx.stage,
        )

    row = TutoringMessage(  # type: ignore[no-untyped-call]  # its __init__ is unannotated
        session_id=session_id,
        course_id=ctx.course_id,
        attempt_id=ctx.attempt_id,
        role="student",
        content=message,
        turn_index=0 if totals.last_turn is None else totals.last_turn + 1,
    )
    db.add(row)
    await db.flush()
    stored = {"id": int(row.id), "turn_index": int(row.turn_index), "content": message}
    await db.commit()
    _LOG.info(
        "apollo_exam_message session_id=%s attempt_id=%s turn_index=%s length=%s",
        session_id,
        ctx.attempt_id,
        stored["turn_index"],
        len(message),
    )
    return {"received": True, "message": stored}
