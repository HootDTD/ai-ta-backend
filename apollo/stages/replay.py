"""A stored grade, replayed without going through ``handle_done``.

``handle_done`` looks the problem up in the teachable pool before it replays,
so a problem pulled after grading would make it raise ``RuntimeError``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.handlers.done import _stored_grade_payload
from apollo.persistence.models import ProblemAttempt, TutoringSession
from apollo.stages.errors import ProblemWithdrawnError
from apollo.stages.guards import refuse
from apollo.stages.model import TEACH_APOLLO


async def replay_stored_grade(
    db: AsyncSession, *, session_id: int, attempt_id: int
) -> dict[str, Any]:
    """The Done response of a graded stage 4 attempt. Writes nothing."""
    sess = (
        await db.execute(select(TutoringSession).where(TutoringSession.id == session_id))
    ).scalar_one()
    attempt = (
        await db.execute(select(ProblemAttempt).where(ProblemAttempt.id == attempt_id))
    ).scalar_one()
    payload = await _stored_grade_payload(db, sess=sess, attempt=attempt)
    if payload is None:
        refuse(ProblemWithdrawnError(), session_id=session_id, stage=TEACH_APOLLO)
    return payload
