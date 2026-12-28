"""What a student has done in a course, stage by stage (contracts 5.2).

Pulled problems are kept: they keep their finished marks.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, NamedTuple

from sqlalchemy import Result, ScalarResult, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.handlers.browse import feedback_from_report, served_overall_from_report
from apollo.persistence.models import Problem, ProblemAttempt, SessionStatus, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.model import GRADED_STAGES, PRACTICE_STAGES, TEACH_APOLLO
from apollo.stages.recommendation import FinishedAttempt

_LOG = logging.getLogger(__name__)


class HistoryRow(NamedTuple):
    """One attempt, in the column order of the query below."""

    attempt_id: int
    session_id: int
    problem_id: int
    result: str | None
    diagnostic_report: Any
    stage: int | None  # None: no stage row, so Teach Apollo
    opened_at: datetime | None
    practice_completed_at: datetime | None
    practice_state: Mapping[str, Any] | None
    concept_id: int | None
    difficulty: str | None
    problem_code: str | None
    quarantined_at: datetime | None
    session_status: str | None
    current_problem_id: int | None


@dataclass(frozen=True)
class ProblemHistory:
    finished: frozenset[int]
    started: frozenset[int]  # begun at this stage and never finished at it
    practised: bool
    grades: Mapping[int, dict[str, Any]]  # best served grade per graded stage
    # Latest finished session per stage that reopens as a recap or a report.
    sessions: Mapping[int, int] = field(default_factory=dict)


@dataclass(frozen=True)
class ResumableSession:
    session_id: int
    stage: int
    problem_code: str
    concept_id: int
    difficulty: str


@dataclass(frozen=True)
class StageHistory:
    problems: Mapping[int, ProblemHistory]  # by database id
    latest_finished: Mapping[int, FinishedAttempt]  # by concept id
    finished_by_concept: Mapping[int, frozenset[int]]
    resumable: ResumableSession | None


@dataclass
class _Marks:
    finished: set[int] = field(default_factory=set)
    seen: set[int] = field(default_factory=set)
    practised: bool = False
    grades: dict[int, dict[str, Any]] = field(default_factory=dict)
    sessions: dict[int, int] = field(default_factory=dict)


def _is_finished(row: HistoryRow, stage: int) -> bool:
    if stage in PRACTICE_STAGES:
        return row.practice_completed_at is not None
    return row.result == "graded"


def _resumable(current: HistoryRow | None) -> ResumableSession | None:
    """``current`` is the current attempt of the active session."""
    if (
        current is None
        or current.stage is None
        or current.result == "graded"
        or _is_finished(current, current.stage)
        or current.quarantined_at is not None
        or current.problem_code is None
        or current.concept_id is None
        or current.difficulty is None
    ):
        return None
    return ResumableSession(
        session_id=current.session_id,
        stage=current.stage,
        problem_code=current.problem_code,
        concept_id=current.concept_id,
        difficulty=current.difficulty,
    )


def fold_history(rows: Iterable[HistoryRow]) -> StageHistory:
    """``rows`` in ascending attempt id, so that a later row wins."""
    marks: dict[int, _Marks] = {}
    latest: dict[int, FinishedAttempt] = {}
    by_concept: dict[int, set[int]] = {}
    current: HistoryRow | None = None
    for row in rows:
        stage = TEACH_APOLLO if row.stage is None else row.stage
        problem = marks.setdefault(row.problem_id, _Marks())
        problem.seen.add(stage)
        if stage in PRACTICE_STAGES and row.opened_at is not None:
            problem.practised = True
        if (
            row.session_status == SessionStatus.active.value
            and row.problem_id == row.current_problem_id
        ):
            current = row
        if not _is_finished(row, stage):
            continue
        problem.finished.add(stage)
        # A session shows only its current problem. Teach Apollo's has no report.
        if stage != TEACH_APOLLO and row.problem_id == row.current_problem_id:
            problem.sessions[stage] = row.session_id
        grade = None
        if stage in GRADED_STAGES:
            grade = served_overall_from_report(row.diagnostic_report)
        if grade is not None:
            best = problem.grades.get(stage)
            # browse's rule: the latest of equal scores, with its own feedback.
            if best is None or grade["score"] >= best["score"]:
                problem.grades[stage] = {
                    **grade,
                    "feedback": feedback_from_report(row.diagnostic_report),
                }
        if row.concept_id is None:
            continue
        by_concept.setdefault(row.concept_id, set()).add(stage)
        summary = None
        if stage in PRACTICE_STAGES:
            summary = (row.practice_state or {}).get("summary")
        latest[row.concept_id] = FinishedAttempt(
            attempt_id=row.attempt_id,
            stage=stage,
            band=None if grade is None else grade["band"],
            summary=summary,
        )
    return StageHistory(
        problems={
            problem_id: ProblemHistory(
                finished=frozenset(problem.finished),
                started=frozenset(problem.seen - problem.finished),
                practised=problem.practised,
                grades=problem.grades,
                sessions=problem.sessions,
            )
            for problem_id, problem in marks.items()
        },
        latest_finished=latest,
        finished_by_concept={concept: frozenset(stages) for concept, stages in by_concept.items()},
        resumable=_resumable(current),
    )


async def load_stage_history(db: AsyncSession, *, user_id: str, course_id: int) -> StageHistory:
    result: Result[Any] = await db.execute(
        select(
            ProblemAttempt.id,
            ProblemAttempt.session_id,
            ProblemAttempt.problem_id,
            ProblemAttempt.result,
            ProblemAttempt.diagnostic_report,
            StageAttempt.stage,
            StageAttempt.opened_at,
            StageAttempt.practice_completed_at,
            StageAttempt.practice_state,
            Problem.concept_id,
            Problem.difficulty,
            Problem.problem_code,
            Problem.quarantined_at,
            TutoringSession.status,
            TutoringSession.current_problem_id,
        )
        .outerjoin(StageAttempt, StageAttempt.attempt_id == ProblemAttempt.id)
        .outerjoin(Problem, Problem.id == ProblemAttempt.problem_id)
        .outerjoin(TutoringSession, TutoringSession.id == ProblemAttempt.session_id)
        .where(ProblemAttempt.user_id == user_id, ProblemAttempt.course_id == course_id)
        .order_by(ProblemAttempt.id)
    )
    rows = [HistoryRow._make(row) for row in result]
    _LOG.debug("apollo_stage_history course_id=%s attempts=%d", course_id, len(rows))
    return fold_history(rows)


async def practised_problem_ids(db: AsyncSession, *, user_id: str, course_id: int) -> set[int]:
    """Database ids of the problems Hoot has walked this student through."""
    ids: ScalarResult[int] = await db.scalars(
        select(StageAttempt.problem_id).where(
            StageAttempt.user_id == user_id,
            StageAttempt.course_id == course_id,
            StageAttempt.stage.in_(PRACTICE_STAGES),
            StageAttempt.opened_at.is_not(None),
        )
    )
    return set(ids)
