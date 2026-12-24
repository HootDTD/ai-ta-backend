"""Which problem a stage may offer and start (contracts 5.2 and 13)."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Result, ScalarResult, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.errors import ProblemNotFoundError
from apollo.overseer.problem_selector import list_problems_for_concept
from apollo.persistence.models import Problem
from apollo.schemas.problem import Problem as ProblemSchema
from apollo.stages.errors import (
    ProblemAlreadyPracticedError,
    ProblemRequiredError,
    StepScriptUnavailableError,
)
from apollo.stages.history import StageHistory, load_stage_history, practised_problem_ids
from apollo.stages.model import DIFFICULTIES, EXAM, PRACTICE_STAGES
from apollo.stages.scripts import usable_script_problem_ids
from config.settings import apollo_stages_generated_practice_only, apollo_stages_tables_ready

_LOG = logging.getLogger(__name__)


def _is_model_written(solution_source: str | None, provenance: Mapping[str, Any] | None) -> bool:
    return solution_source == "generated" and (provenance or {}).get("writer") == "apollo_stages"


@dataclass(frozen=True)
class StagePool:
    """One concept's teachable problems and what decides who may use them."""

    problems: Sequence[ProblemSchema]
    scripted: frozenset[int]  # database ids with a usable, current step script
    held_back: frozenset[int]  # model-written ids kept from stages 4 and 5
    history: StageHistory

    def _allows(self, stage: int, database_id: int | None) -> bool:
        if stage in PRACTICE_STAGES:
            return database_id in self.scripted
        if database_id is None or database_id in self.held_back:
            return False
        done = self.history.problems.get(database_id)
        return done is None or not done.practised

    def offered(self, stage: int, difficulty: str | None = None) -> list[ProblemSchema]:
        return [
            problem
            for problem in self.problems
            if (difficulty is None or problem.difficulty == difficulty)
            and self._allows(stage, problem.database_id)
        ]

    def empty_reason(self, stage: int, difficulty: str | None) -> str | None:
        """Why nothing is offered, or ``None`` when something is."""
        if self.offered(stage, difficulty):
            return None
        at_difficulty = [
            problem
            for problem in self.problems
            if difficulty is None or problem.difficulty == difficulty
        ]
        if not at_difficulty:
            return "no_problems"
        if stage in PRACTICE_STAGES:
            return "no_script"
        if all(problem.database_id in self.held_back for problem in at_difficulty):
            return "generated_practice_only"
        return "all_practiced"

    def other_difficulties(self, stage: int, difficulty: str | None) -> list[str]:
        return [
            other for other in DIFFICULTIES if other != difficulty and self.offered(stage, other)
        ]


def _model_written_ids(problems: Iterable[Any]) -> set[int]:
    """Ids of the model-written ones among problem rows."""
    return {p.id for p in problems if _is_model_written(p.solution_source, p.provenance)}


async def held_back_problem_ids(db: AsyncSession, *, course_id: int, concept_id: int) -> set[int]:
    """Model-written problems the course keeps from stages 4 and 5.

    Call only with the latch on: the course setting does not check it.
    """
    if not apollo_stages_generated_practice_only(course_id):
        return set()
    result: Result[Any] = await db.execute(
        select(Problem.id, Problem.solution_source, Problem.provenance).where(
            Problem.course_id == course_id, Problem.concept_id == concept_id
        )
    )
    return _model_written_ids(result)


async def load_stage_pool(
    db: AsyncSession, *, user_id: str, course_id: int, concept_id: int
) -> StagePool:
    problems = await list_problems_for_concept(db, concept_id=concept_id, search_space_id=course_id)
    # The pool's schema objects lack the columns that scripts are checked against.
    result: ScalarResult[Problem] = await db.scalars(
        select(Problem).where(Problem.id.in_([problem.database_id for problem in problems]))
    )
    rows = result.all()
    scripted = await usable_script_problem_ids(db, rows)
    held_back = (
        _model_written_ids(rows) if apollo_stages_generated_practice_only(course_id) else set()
    )
    history = await load_stage_history(db, user_id=user_id, course_id=course_id)
    _LOG.debug(
        "apollo_stage_pool course_id=%s concept_id=%s problems=%d scripted=%d held_back=%d",
        course_id,
        concept_id,
        len(problems),
        len(scripted),
        len(held_back),
    )
    return StagePool(
        problems=problems,
        scripted=frozenset(scripted),
        held_back=frozenset(held_back),
        history=history,
    )


async def select_for_stage(
    db: AsyncSession,
    *,
    user_id: str,
    course_id: int,
    concept_id: int,
    stage: int,
    problem_code: str | None,
) -> ProblemSchema:
    """The problem a stage 1, 2, 3 or 5 session starts on; the student picks it.

    Repeats are allowed and the problem's difficulty is not checked.
    """
    if problem_code is None:
        raise ProblemRequiredError()
    pool = await load_stage_pool(db, user_id=user_id, course_id=course_id, concept_id=concept_id)
    problem = next((p for p in pool.problems if p.id == problem_code), None)
    if problem is None or (stage == EXAM and problem.database_id in pool.held_back):
        raise ProblemNotFoundError(problem_id=problem_code, concept_id=concept_id)
    if problem not in pool.offered(stage):
        _LOG.info(
            "apollo_stage_pick_refused course_id=%s concept_id=%s stage=%s problem=%s",
            course_id,
            concept_id,
            stage,
            problem_code,
        )
        if stage == EXAM:
            raise ProblemAlreadyPracticedError()
        raise StepScriptUnavailableError()
    return problem


async def teach_exclusions(
    db: AsyncSession, *, user_id: str, course_id: int, concept_id: int
) -> list[int]:
    """Database ids a Teach Apollo start must skip; empty while the latch is off.

    This protects the grade, so it does not depend on the course list.
    """
    if not apollo_stages_tables_ready():
        return []
    excluded = await practised_problem_ids(db, user_id=user_id, course_id=course_id)
    excluded |= await held_back_problem_ids(db, course_id=course_id, concept_id=concept_id)
    return sorted(excluded)
