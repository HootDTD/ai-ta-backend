"""One model-written problem, from brief to verdict, and the insert of a passing one.

``author_problem`` touches no database, so the model comparison uses it too.
Model calls and SymPy run in threads.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, TypeVar

from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import StructuredLLMError
from apollo.persistence.models import Problem
from apollo.schemas.problem import Difficulty
from apollo.stages.authoring import jobs
from apollo.stages.authoring.checks import (
    CheckFailure,
    CheckName,
    FormattedProblem,
    check_cold_solve,
    check_format,
    check_leak,
    check_near_copy,
    check_numbers,
)
from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.problem_draft import ProblemDraft
from apollo.stages.authoring.writer import ConceptBrief, write_problem
from apollo.stages.script_schema import StoredScript
from apollo.stages.script_store import save_script
from apollo.stages.script_writer import _OUTAGES, _UNREADABLE, Excerpt, WrittenScript
from apollo.stages.scripts import solution_fingerprint
from config import models

_Result = TypeVar("_Result")

OnCharge = Callable[[Charge], Awaitable[None]]


@dataclass(frozen=True)
class Authored:
    """A problem that passed every check, ready to insert."""

    payload: dict[str, Any]
    stored: StoredScript
    draft: ProblemDraft
    charges: tuple[Charge, ...]
    checks: dict[str, Any]


@dataclass(frozen=True)
class Discard:
    check: CheckName
    reason: str

    @property
    def check_class(self) -> str:
        return jobs.discard_class(self.check)


class AuthoringOutage(Exception):
    """The provider failed, so nothing is decided about the problem."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        super().__init__(kind)


class _Calls:
    """Runs the paid steps in a thread and reports each call they made."""

    def __init__(self, on_charge: OnCharge, client: Any | None) -> None:
        self.charges: list[Charge] = []
        self._on_charge = on_charge
        self._client = client

    async def run(self, step: Callable[..., _Result], *args: Any, **kwargs: Any) -> _Result:
        reported = len(self.charges)
        try:
            return await asyncio.to_thread(
                step, *args, charges=self.charges, client=self._client, **kwargs
            )
        finally:
            await self._report(self.charges[reported:])

    async def _report(self, charges: list[Charge]) -> None:
        # Every call already made is reported before the first refusal is raised.
        stop: Exception | None = None
        for charge in charges:
            try:
                await self._on_charge(charge)
            except Exception as error:
                stop = stop or error
        if stop is not None:
            raise stop


async def author_problem(
    brief: ConceptBrief,
    *,
    difficulty: Difficulty,
    code: str,
    excerpts: Sequence[Excerpt] = (),
    on_charge: OnCharge,
    client: Any | None = None,
) -> Authored | Discard:
    """Write a problem and run the five checks, with at most one format repair.

    ``on_charge`` is awaited for every call; what it raises stops the run.
    Raises ``AuthoringOutage``.
    """
    calls = _Calls(on_charge, client)

    async def write(**repair: Any) -> dict[str, Any] | CheckFailure:
        try:
            result = await calls.run(
                write_problem, brief, excerpts, difficulty=difficulty, **repair
            )
        except StructuredLLMError as error:
            if error.kind in _OUTAGES:
                raise AuthoringOutage(error.kind) from error
            if error.kind in _UNREADABLE:
                return CheckFailure("format", f"{error.kind}: {error.detail}", True)
            # A refusal's detail is the model's own text, so only the kind is kept.
            return CheckFailure("format", f"writer reply: {error.kind}", False)
        return result.data

    async def structure(
        reply: dict[str, Any] | CheckFailure,
    ) -> tuple[FormattedProblem, StoredScript] | CheckFailure:
        if isinstance(reply, CheckFailure):
            return reply
        formatted = await asyncio.to_thread(
            check_format, reply, brief, code=code, difficulty=difficulty
        )
        if isinstance(formatted, CheckFailure):
            return formatted
        stored = await asyncio.to_thread(check_numbers, formatted.draft, formatted.facts)
        return stored if isinstance(stored, CheckFailure) else (formatted, stored)

    reply = await write()
    built = await structure(reply)
    repaired = isinstance(built, CheckFailure) and built.repairable
    if isinstance(built, CheckFailure) and built.repairable:
        previous = None if isinstance(reply, CheckFailure) else reply
        built = await structure(await write(previous_draft=previous, errors=(built.reason,)))
    if isinstance(built, CheckFailure):
        return Discard(built.check, built.reason)

    formatted, stored = built
    failure = check_near_copy(formatted.facts.problem_text, brief)
    if failure is None:
        try:
            failure = await calls.run(check_cold_solve, formatted.facts, stored)
        except StructuredLLMError as error:
            raise AuthoringOutage(error.kind) from error
    if failure is None:
        failure = await calls.run(check_leak, formatted.payload, stored)
    if failure is not None:
        return Discard(failure.check, failure.reason)

    residual = stored.checks_summary.residual
    checks = {
        "kind": stored.kind,
        "residual_checked": residual.checked,
        "residual_not_checkable": residual.not_checkable,
        "repaired": repaired,
    }
    return Authored(formatted.payload, stored, formatted.draft, tuple(calls.charges), checks)


async def insert_problem(db: AsyncSession, job: jobs.ClaimedJob, authored: Authored) -> int | None:
    """The problem, its usable script and the job's completion, in one commit.

    ``None``, with nothing written, when ``job`` is no longer this worker's.
    """
    model, effort, _, _ = models.STAGE_CALLS["problem_writer"]
    provenance = {
        "source": "generated",
        "writer": "apollo_stages",
        "model": model,
        "effort": effort,
        "checks": authored.checks,
        "job_id": job.id,
    }
    problem = Problem.from_pydantic_payload(
        authored.payload,
        course_id=job.course_id,
        concept_id=job.concept_id,
        tier=2,
        solution_source="generated",
        provenance=provenance,
    )
    db.add(problem)
    await db.flush()
    # Fingerprint what JSONB gives back: it returns 1e16 as an integer.
    await db.refresh(problem)
    problem_id = int(problem.id)
    await save_script(
        db,
        problem_id=problem_id,
        course_id=job.course_id,
        fingerprint=solution_fingerprint(problem),
        written=WrittenScript(
            "usable", None, authored.stored, None, (), model=model, reasoning_effort=effort
        ),
    )
    if not await jobs.complete(db, job, result_problem_id=problem_id, model=model):
        await db.rollback()
        return None
    await db.commit()
    return problem_id
