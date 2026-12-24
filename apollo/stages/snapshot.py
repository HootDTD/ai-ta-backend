"""What the stages add to the session snapshot. Read-only."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Any, cast

from pydantic import ValidationError
from sqlalchemy import Result, exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import (
    Concept,
    Problem,
    ProblemAttempt,
    SessionStatus,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.stage_models import StageAttempt
from apollo.schemas.problem import Problem as ProblemSchema
from apollo.stages.exam import snapshot as exam_snapshot
from apollo.stages.model import PRACTICE_STAGES, TEACH_APOLLO
from apollo.stages.practice import snapshot as practice_snapshot
from config.settings import apollo_stages_enabled_for_course

_LOG = logging.getLogger(__name__)

_TUTOR_INTENT = "hoot_tutor"
_TUTOR_FIELDS = (("citations", list), ("step", int), ("action", str))
_PUBLIC_PROBLEM_FIELDS = {
    "id",
    "concept_id",
    "difficulty",
    "problem_text",
    "given_values",
    "target_unknown",
}
_CLOSED_REASONS = {
    "problem_withdrawn": "This problem was removed from the course.",
    "replaced": "You started a newer session in this course.",
    "ended_by_student": "You ended this session.",
}


async def build_stage_snapshot(
    db: AsyncSession,
    *,
    session: TutoringSession,
    attempt_id: int | None,
    messages: Sequence[TutoringMessage],
) -> dict[str, Any]:
    """Keys to lay over today's snapshot. Empty for a session with no stage row
    in a course that is not on."""
    stage_row = await db.get(StageAttempt, attempt_id) if attempt_id is not None else None
    if stage_row is None and not apollo_stages_enabled_for_course(int(session.course_id)):
        return {}
    stage = TEACH_APOLLO if stage_row is None else stage_row.stage
    active = session.status == SessionStatus.active.value

    problem: Problem | None = None
    concept_slug: str = ""
    if stage_row is not None or not active:
        rows: Result[Any] = await db.execute(
            select(Problem, Concept.slug)
            .join(Concept, Concept.id == Problem.concept_id)
            .where(
                Problem.id == session.current_problem_id,
                Problem.course_id == session.course_id,
            )
        )
        found = cast("tuple[Problem, str] | None", rows.one_or_none())
        if found is not None:
            problem, concept_slug = found
    withdrawn = problem is not None and problem.quarantined_at is not None

    payload: dict[str, Any] = {}
    if stage_row is not None:
        attempt = await db.get(ProblemAttempt, attempt_id)
        assert attempt is not None  # the stage row's foreign key
        family = practice_snapshot if stage in PRACTICE_STAGES else exam_snapshot
        payload = await family.build(
            db, session=session, attempt=attempt, stage_row=stage_row, messages=messages
        )
        payload.pop("closed", None)
        payload["ask_hoot_available"] = False
        payload["messages"] = [_stage_message(m) for m in messages]
        # Today's snapshot drops a pulled problem; a recap or report still needs it.
        if problem is not None and withdrawn:
            public = _public_problem(problem, concept_slug)
            if public is not None:
                payload["problem"] = public

    payload["stage"] = stage
    if not active:
        code = "problem_withdrawn" if withdrawn else await _why_not_withdrawn(db, session=session)
        payload["closed"] = {"reason_code": code, "reason": _CLOSED_REASONS[code]}
    return payload


async def _why_not_withdrawn(db: AsyncSession, *, session: TutoringSession) -> str:
    later = await db.scalar(
        select(
            exists().where(
                TutoringSession.user_id == session.user_id,
                TutoringSession.course_id == session.course_id,
                TutoringSession.id > session.id,
            )
        )
    )
    return "replaced" if later else "ended_by_student"


def _public_problem(row: Problem, concept_slug: str) -> dict[str, Any] | None:
    try:
        problem = ProblemSchema.model_validate(row.to_pydantic_payload(concept_slug=concept_slug))
    except ValidationError:
        _LOG.warning("apollo_stage_snapshot problem %s has an invalid payload", row.id)
        return None
    return problem.model_dump(include=_PUBLIC_PROBLEM_FIELDS)


def _stage_message(m: TutoringMessage) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": m.id,
        "role": m.role,
        "content": m.content,
        "turn_index": m.turn_index,
    }
    if m.intent != _TUTOR_INTENT:
        return out
    out["intent"] = _TUTOR_INTENT
    metadata = m.message_metadata
    tutor = metadata.get("tutor") if isinstance(metadata, dict) else None
    if isinstance(tutor, dict):
        out.update(
            {key: tutor[key] for key, kind in _TUTOR_FIELDS if isinstance(tutor.get(key), kind)}
        )
    return out
