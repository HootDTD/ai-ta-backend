"""What a practice session adds to the session snapshot."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import ProblemAttempt, TutoringMessage, TutoringSession
from apollo.persistence.stage_models import StageAttempt


async def build(
    db: AsyncSession,
    *,
    session: TutoringSession,
    attempt: ProblemAttempt,
    stage_row: StageAttempt,
    messages: Sequence[TutoringMessage],
) -> dict[str, Any]:
    """Extra snapshot keys. None until this stage family is served."""
    return {}
