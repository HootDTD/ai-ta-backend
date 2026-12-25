"""Completion, recap and XP of a practice attempt (contracts 6.6).

No grade word, score or percentage anywhere: practice writes no
``ProblemAttempt.result``, no report and no grading or learner-model row.
``turn_store.finish_turn`` runs these inside the completing transaction.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import asdict
from typing import Any

from sqlalchemy import exists, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.overseer.xp import compute_progress_envelope, compute_xp_earned
from apollo.persistence.models import StudentProgress
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.picker import _EMPTY_REASONS
from apollo.stages.practice.state import PracticeState
from apollo.stages.recommendation import FinishedAttempt, recommend
from apollo.stages.script_schema import StoredScript
from apollo.stages.selection import load_stage_pool

_LOG = logging.getLogger(__name__)

_BASE_XP = {WALKTHROUGH: 10, GUIDED: 20, COACHED: 30}
# Coached: the final answer closed these without the student going through them.
_OWN_ROUTE = "Your own route"


async def is_repeat(
    db: AsyncSession, *, user_id: str, problem_id: int, stage: int, attempt_id: int
) -> bool:
    """Whether another attempt at this problem and recorded stage was completed."""
    earlier = exists().where(
        StageAttempt.user_id == user_id,
        StageAttempt.problem_id == problem_id,
        StageAttempt.stage == stage,
        StageAttempt.practice_completed_at.is_not(None),
        StageAttempt.attempt_id != attempt_id,
    )
    return bool(await db.scalar(select(earlier)))


def practice_xp(stage: int, difficulty: str, repeat: bool) -> int:
    return compute_xp_earned(
        overall_score=_BASE_XP[stage], difficulty=difficulty, is_reattempt=repeat
    )


def build_recap(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    started_stage: int,
    xp: int,
    repeat: bool,
    available: Sequence[int],
) -> dict[str, Any]:
    """The recap as stored: ``progress`` and ``next``'s readiness are added when served."""
    # recommend reads the stage and summary only, so the attempt id is unused here.
    latest = FinishedAttempt(
        attempt_id=0, stage=stage, band=None, summary=state.summary.model_dump()
    )
    return {
        "stage": stage,
        "started_stage": started_stage,
        "steps": _recap_steps(state),
        "mistakes": [
            written.usual_mistake
            for written, step in zip(script.steps, state.steps, strict=True)
            if step.misses or step.retried  # a drop resets the misses
        ],
        "next": asdict(recommend(latest, available)),
        "xp_earned": xp,
        "repeat": repeat,
    }


def _recap_steps(state: PracticeState) -> list[dict[str, Any]]:
    """One row a step, with those of the student's own route as a single row."""
    first = next((i for i, step in enumerate(state.steps) if step.own_route), None)
    rows = [
        (_OWN_ROUTE, "own") if position == first else (name, step.outcome)
        for position, (name, step) in enumerate(zip(state.step_names, state.steps, strict=True))
        if position == first or not step.own_route
    ]
    return [
        {"index": number, "name": name, "outcome": outcome}
        for number, (name, outcome) in enumerate(rows, start=1)
    ]


async def serve_recap(
    db: AsyncSession,
    stored: dict[str, Any],
    *,
    user_id: str,
    course_id: int,
    concept_id: int | None,
    difficulty: str | None,
    progress: dict[str, Any],
) -> dict[str, Any]:
    """The stored recap with ``progress``, and whether the recommended stage has
    a problem today, in the picker's words."""
    assert concept_id is not None  # a stage session is started on a concept
    pool = await load_stage_pool(db, user_id=user_id, course_id=course_id, concept_id=concept_id)
    reason = pool.empty_reason(stored["next"]["stage"], difficulty)
    following = {
        **stored["next"],
        "ready": reason is None,
        "not_ready_reason": None if reason is None else _EMPTY_REASONS[reason],
    }
    return {**stored, "next": following, "progress": progress}


def progress_envelope(*, xp_earned: int, xp_before: int, xp_after: int) -> dict[str, Any]:
    """The envelope Done returns."""
    return asdict(
        compute_progress_envelope(xp_earned=xp_earned, xp_before=xp_before, xp_after=xp_after)
    )


async def read_progress(db: AsyncSession, *, user_id: str, course_id: int) -> dict[str, Any]:
    """The zero-delta envelope. Reads only: ``load_progress`` would commit."""
    total = await db.scalar(
        select(StudentProgress.xp_total).where(
            StudentProgress.user_id == user_id, StudentProgress.course_id == course_id
        )
    )
    xp = 0 if total is None else int(total)
    return progress_envelope(xp_earned=0, xp_before=xp, xp_after=xp)
