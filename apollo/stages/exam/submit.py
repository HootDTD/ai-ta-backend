"""Submitting an Exam: what the done route runs for a stage 5 session."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.neo4j_client import Neo4jClient
from apollo.stages.errors import StageNotAvailableError
from apollo.stages.guards import StageContext


async def handle_exam_done(
    db: AsyncSession,
    *,
    neo: Neo4jClient | None,
    session_id: int,
    user_id: str,
    ctx: StageContext,
) -> dict[str, Any]:
    """Refused until the Exam is served."""
    raise StageNotAvailableError()
