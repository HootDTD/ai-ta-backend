"""The request for more model-written problems, called where the pool is read."""

from __future__ import annotations


async def request_topup(
    *, course_id: int, concept_id: int, difficulty: str | None, user_id: str
) -> bool:
    """Whether a top-up was queued. Never raises and never waits on a model."""
    return False
