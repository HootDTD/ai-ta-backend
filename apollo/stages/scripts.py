"""Reading a problem's step script and telling whether it is still usable.

A script is usable when its status says so, it was written for the problem as
it is now (``solution_fingerprint`` covers what the script was derived from) and
a person has confirmed every value in it that was read from course material.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import Any, cast

from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript

# Added to steps after authoring, for grading. They do not change the solution.
_ANNOTATION_KEYS = frozenset({"entity_key", "declared_paths"})


def solution_fingerprint(problem: Problem) -> str:
    """sha256 of the reference steps, given values and target unknown."""
    document: dict[str, Any] = dict(problem.reference_solution or {})
    steps = document.get("steps") or []
    canonical = json.dumps(
        {
            "steps": [
                {key: value for key, value in step.items() if key not in _ANNOTATION_KEYS}
                for step in steps
            ],
            "given_values": problem.given_values or {},
            "target_unknown": problem.target_unknown or "",
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def unconfirmed_inputs(script: Mapping[str, Any]) -> list[tuple[int, dict[str, Any]]]:
    """(step number, input) for each course-material value nobody has confirmed.

    Code cannot check such a value; ``verified`` is a person's confirmation.
    """
    return [
        (number, item)
        for number, step in enumerate(script.get("steps") or [], 1)
        for item in step.get("inputs") or []
        if (item.get("source") or {}).get("kind") == "material" and not item.get("verified")
    ]


async def load_usable_script(db: AsyncSession, problem: Problem) -> ProblemStepScript | None:
    """The problem's script, or ``None`` when missing, unusable or stale."""
    row = (
        await db.execute(
            select(ProblemStepScript).where(
                ProblemStepScript.problem_id == problem.id,
                ProblemStepScript.status == "usable",
            )
        )
    ).scalar_one_or_none()
    if row is None or row.solution_fingerprint != solution_fingerprint(problem):
        return None
    return None if unconfirmed_inputs(cast("dict[str, Any]", row.script)) else row


async def usable_script_problem_ids(db: AsyncSession, problems: Sequence[Problem]) -> set[int]:
    """Database ids of the problems that have a usable script, in one query."""
    current = {problem.id: solution_fingerprint(problem) for problem in problems}
    result: Result[Any] = await db.execute(
        select(
            ProblemStepScript.problem_id,
            ProblemStepScript.solution_fingerprint,
            ProblemStepScript.script,
        ).where(
            ProblemStepScript.problem_id.in_(current),
            ProblemStepScript.status == "usable",
        )
    )
    return {
        problem_id
        for problem_id, stored, script in result
        if current[problem_id] == stored and not unconfirmed_inputs(script)
    }
