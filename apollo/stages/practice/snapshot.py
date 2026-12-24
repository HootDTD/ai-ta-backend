"""What a practice session adds to the session snapshot. Read-only."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import ProblemAttempt, TutoringMessage, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.practice import finish, turn_store
from apollo.stages.practice.state import load_state


async def build(
    db: AsyncSession,
    *,
    session: TutoringSession,
    attempt: ProblemAttempt,
    stage_row: StageAttempt,
    messages: Sequence[TutoringMessage],
) -> dict[str, Any]:
    """``practice``, plus ``recap`` once the attempt is finished. Needs no script."""
    own = [message for message in messages if message.attempt_id == attempt.id]
    payload: dict[str, Any] = {"practice": turn_store.view_of(stage_row, own)}
    if stage_row.practice_completed_at is None:
        return payload
    state = load_state(stage_row.practice_state)  # type: ignore[arg-type]  # untyped column
    if state is None or state.recap is None:  # both are written with the completion marker
        return payload
    user_id, course_id = str(session.user_id), int(session.course_id)
    payload["recap"] = await finish.serve_recap(
        db,
        state.recap,
        user_id=user_id,
        course_id=course_id,
        concept_id=session.concept_id,  # type: ignore[arg-type]  # untyped column
        difficulty=str(attempt.difficulty),
        progress=await finish.read_progress(db, user_id=user_id, course_id=course_id),
    )
    return payload
