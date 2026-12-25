"""Writing ``internal.problem_step_scripts``, and the run over one course's problems.

Owner sessions only: ``app_runtime`` has SELECT on the table and nothing else
(contracts 3.2). Reading a usable script is ``apollo.stages.scripts``.
"""

from __future__ import annotations

import asyncio
import copy
import logging
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal, cast

from sqlalchemy import Result, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages.script_schema import ProblemFacts, document_sha, script_sha
from apollo.stages.script_writer import (
    ScriptWriterOutage,
    WrittenScript,
    gather_excerpts,
    write_script,
)
from apollo.stages.scripts import (
    load_usable_script,
    solution_fingerprint,
    unconfirmed_inputs,
)
from database.models import Course

logger = logging.getLogger(__name__)

Outcome = Literal["usable", "unusable", "error", "kept_previous"]


@dataclass(frozen=True)
class ProblemReport:
    problem_id: int
    code: str
    outcome: Outcome
    reason: str | None
    steps: int
    residual_checked: int
    residual_not_checkable: int
    excerpts: int
    calls: int
    cost_usd: Decimal


@dataclass(frozen=True)
class CourseReport:
    problems: tuple[ProblemReport, ...]
    stopped_by_budget: bool

    @property
    def total_cost_usd(self) -> Decimal:
        return sum((line.cost_usd for line in self.problems), Decimal(0))


async def save_script(
    db: AsyncSession,
    *,
    problem_id: int,
    course_id: int,
    fingerprint: str,
    written: WrittenScript,
) -> None:
    """Insert or replace the problem's script; the caller commits.

    ``fingerprint`` is the one of the problem as it was read, so a problem edited
    while the model was writing leaves a stale script.
    """
    stored = written.stored
    document = {"draft": written.draft} if stored is None else stored.model_dump(mode="json")
    await db.merge(
        ProblemStepScript(
            problem_id=problem_id,
            course_id=course_id,
            status=written.status,
            unusable_reason=written.reason,
            script=document,
            script_sha=document_sha(document) if stored is None else script_sha(stored),
            solution_fingerprint=fingerprint,
            model=written.model,
            reasoning_effort=written.reasoning_effort,
        )
    )


async def mark_unusable(db: AsyncSession, *, problem_id: int, course_id: int, reason: str) -> bool:
    """Withdraw a problem's script; ``False`` when the course has no such problem.

    The caller commits.
    """
    problem = (
        await db.execute(
            select(Problem).where(Problem.id == problem_id, Problem.course_id == course_id)
        )
    ).scalar_one_or_none()
    if problem is None:
        return False
    # Any: the legacy Column typing rejects plain assignments.
    row: Any = await db.get(ProblemStepScript, problem_id)
    if row is None:
        row = ProblemStepScript(
            problem_id=problem_id,
            course_id=course_id,
            script={},
            script_sha=document_sha({}),
            solution_fingerprint=solution_fingerprint(problem),
        )
        db.add(row)
    row.status = "unusable"
    row.unusable_reason = reason
    return True


async def confirm_material(
    db: AsyncSession, *, problem_id: int, course_id: int, sha: str | None
) -> tuple[str, list[tuple[int, dict[str, Any]]]]:
    """The script's sha and the course-material values waiting for a person.

    They are recorded as confirmed only when ``sha`` is that of the script as it
    is now, so nobody confirms a value they were not shown. The caller commits.
    """
    # Any: the legacy Column typing rejects plain assignments.
    row: Any = await db.get(ProblemStepScript, problem_id)
    if row is None or row.course_id != course_id or row.status != "usable":
        return "", []
    problem = await db.get_one(Problem, problem_id)
    if row.solution_fingerprint != solution_fingerprint(problem):
        return "", []
    document = copy.deepcopy(row.script)
    waiting = unconfirmed_inputs(document)
    shown = str(row.script_sha)
    if waiting and sha == shown:
        for _, item in waiting:
            item["verified"] = True
        row.script = document
        row.script_sha = document_sha(document)
    return shown, waiting


async def count_teachable_problems(db: AsyncSession, course_id: int) -> int:
    count = await db.scalar(
        select(func.count())
        .select_from(Problem)
        .where(Problem.course_id == course_id, Problem.tier == 2)
    )
    return int(count or 0)


async def problems_to_write(
    db: AsyncSession, course_id: int, *, problem_id: int | None = None, force: bool = False
) -> list[Problem]:
    """The course's live hand-written problems that need a script.

    A problem with a script for its current solution, usable or not, is skipped
    unless ``force``: a rewrite costs money, and a new ``script_sha`` stops the
    students who are in the middle of the old script.
    """
    query = select(Problem).where(
        Problem.course_id == course_id,
        Problem.tier == 2,
        Problem.quarantined_at.is_(None),
        # Most rows have no provenance source, and NULL != 'generated' is not true.
        func.coalesce(Problem.provenance["source"].as_string(), "") != "generated",
    )
    if problem_id is not None:
        query = query.where(Problem.id == problem_id)
    problems = list((await db.execute(query.order_by(Problem.id))).scalars())
    if force:
        return problems
    rows: Result[Any] = await db.execute(
        select(ProblemStepScript.problem_id, ProblemStepScript.solution_fingerprint).where(
            ProblemStepScript.problem_id.in_([problem.id for problem in problems])
        )
    )
    written = {problem_id: fingerprint for problem_id, fingerprint in rows}
    return [
        problem for problem in problems if written.get(problem.id) != solution_fingerprint(problem)
    ]


async def write_course_scripts(
    session_factory: async_sessionmaker[AsyncSession],
    course_id: int,
    *,
    problem_id: int | None = None,
    force: bool = False,
    max_usd: Decimal,
    client: Any | None = None,
) -> CourseReport:
    """Write and commit a script for each problem that needs one, one at a time.

    No session is open while the model writes. No problem is started once the
    spend has reached ``max_usd``.
    """
    async with session_factory() as db:
        course_name = await db.scalar(select(Course.name).where(Course.id == course_id))
        ids = [
            cast(int, problem.id)
            for problem in await problems_to_write(
                db, course_id, problem_id=problem_id, force=force
            )
        ]
    lines: list[ProblemReport] = []
    spent = Decimal(0)
    for number in ids:
        if spent >= max_usd:
            logger.warning(
                "script_budget_reached course=%s spent_usd=%s max_usd=%s written=%d of=%d",
                course_id,
                f"{spent:f}",
                max_usd,
                len(lines),
                len(ids),
            )
            return CourseReport(tuple(lines), stopped_by_budget=True)
        line = await _write_one(
            session_factory,
            course_id=course_id,
            problem_id=number,
            course_name=course_name,
            client=client,
        )
        spent += line.cost_usd
        lines.append(line)
    return CourseReport(tuple(lines), stopped_by_budget=False)


async def _write_one(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    course_id: int,
    problem_id: int,
    course_name: str | None,
    client: Any | None,
) -> ProblemReport:
    async with session_factory() as db:
        problem = await db.get_one(Problem, problem_id)
        # Read before the excerpts: a failed retrieval rolls back and expires the row.
        facts = ProblemFacts.from_row(problem)
        fingerprint = solution_fingerprint(problem)
        code = str(problem.problem_code)
        excerpts = await gather_excerpts(
            db, course_id=course_id, problem_id=problem_id, problem_text=facts.problem_text
        )

    def report(
        outcome: Outcome,
        reason: str | None,
        costs: tuple[Decimal, ...],
        written: WrittenScript | None = None,
    ) -> ProblemReport:
        stored = written.stored if written else None
        residual = stored.checks_summary.residual if stored else None
        return ProblemReport(
            problem_id=problem_id,
            code=code,
            outcome=outcome,
            reason=reason,
            steps=len(stored.steps) if stored else 0,
            residual_checked=residual.checked if residual else 0,
            residual_not_checkable=residual.not_checkable if residual else 0,
            excerpts=len(excerpts),
            calls=len(costs),
            cost_usd=sum(costs, Decimal(0)),
        )

    try:
        written = await asyncio.to_thread(
            write_script,
            facts,
            excerpts,
            course_name=course_name,
            problem_code=code,
            client=client,
        )
    except ScriptWriterOutage as outage:
        logger.warning("script_outage problem=%s reason=%s", code, outage)
        return report("error", str(outage), tuple(usage.cost_usd for usage in outage.usages))
    costs = tuple(usage.cost_usd for usage in written.usages)

    async with session_factory() as db:
        problem = await db.get_one(Problem, problem_id)
        if written.status == "unusable" and await load_usable_script(db, problem) is not None:
            logger.warning("script_kept_previous problem=%s reason=%s", code, written.reason)
            return report("kept_previous", written.reason, costs, written)
        await save_script(
            db,
            problem_id=problem_id,
            course_id=course_id,
            fingerprint=fingerprint,
            written=written,
        )
        await db.commit()
    reason = written.reason
    if written.stored and (waiting := unconfirmed_inputs(written.stored.model_dump(mode="json"))):
        named = ", ".join(f"step {number} {item['symbol']}" for number, item in waiting)
        reason = f"not offered until confirm-material: {named}"
    return report(written.status, reason, costs, written)
