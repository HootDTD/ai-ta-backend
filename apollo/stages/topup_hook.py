"""The request for more model-written problems, called where the pool is read."""

from __future__ import annotations

import logging

from apollo.stages.authoring.topup import schedule_topup

_LOG = logging.getLogger(__name__)


async def request_topup(
    *, course_id: int, concept_id: int, difficulty: str | None, user_id: str
) -> bool:
    """Whether a top-up was queued. Never raises and never waits on a model."""
    try:
        return await schedule_topup(
            course_id=course_id, concept_id=concept_id, difficulty=difficulty, user_id=user_id
        )
    except Exception:  # noqa: BLE001 - the student's request succeeds without it
        _LOG.exception("apollo_topup_failed course_id=%s concept_id=%s", course_id, concept_id)
        return False
