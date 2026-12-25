"""The operator CLI's read-only queries: preflight findings and the listings.

Nothing here writes. An environment value is never reported, other than the
daily cap and the two course lists.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast, get_args

from sqlalchemy import Result, ScalarResult, Table, inspect, select
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.overseer.grounding import is_solution_bearing
from apollo.persistence.models import Concept, Problem
from apollo.persistence.stage_models import (
    ProblemAuthoringJob,
    ProblemStepScript,
    StageAttempt,
)
from apollo.schemas.problem import Difficulty
from apollo.stages.authoring import spend
from apollo.stages.authoring.writer import load_brief
from apollo.stages.scripts import (
    solution_fingerprint,
    unconfirmed_inputs,
    usable_script_problem_ids,
)
from apollo.stages.selection import _is_model_written
from config.settings import (
    apollo_stages_authoring_course_ids,
    apollo_stages_authoring_daily_usd_cap,
    apollo_stages_course_ids,
    apollo_stages_tables_ready,
)
from database.models import Document

_STAGE_TABLES = cast(
    "tuple[Table, ...]",
    (StageAttempt.__table__, ProblemStepScript.__table__, ProblemAuthoringJob.__table__),
)
_WANTED_EXAMPLES = 2
# A job waiting longer than this means no worker is taking the queue.
_OVERDUE = timedelta(hours=1)
_WRITE_SCRIPTS = "run python -m scripts.apollo_write_step_scripts write first"
# Short words only when nothing but letters would extend them: "hw2_sols" but not "solvents".
_KEY_TITLE = re.compile(
    r"(?i)solution|answer|mark(ing)? scheme|(?<![a-z])(sol|soln|key)s?(?![a-z])"
)


@dataclass(frozen=True)
class Finding:
    name: str
    status: Literal["ok", "info", "warn", "fail"]
    detail: str


@dataclass(frozen=True)
class ModelWritten:
    problem_id: int
    code: str
    concept_id: int
    difficulty: str
    state: str  # "live", or why it is out of the pool


async def list_documents(db: AsyncSession, *, course_id: int) -> list[tuple[int, str, bool]]:
    """Each document of the course, and whether it looks like it holds solutions."""
    rows: Result[Any] = await db.execute(
        select(Document.id, Document.title, Document.metadata_)
        .where(Document.course_id == course_id)
        .order_by(Document.id)
    )
    return [
        (
            row.id,
            row.title,
            bool(_KEY_TITLE.search(row.title)) or is_solution_bearing({"metadata": row.metadata_}),
        )
        for row in rows
    ]


async def concept_in_course(db: AsyncSession, *, course_id: int, concept_id: int) -> bool:
    found = await db.scalar(
        select(Concept.id).where(Concept.id == concept_id, Concept.course_id == course_id)
    )
    return found is not None


async def list_model_written(db: AsyncSession, *, course_id: int) -> list[ModelWritten]:
    """Every model-written problem of the course, pulled ones included."""
    rows: ScalarResult[Problem] = await db.scalars(
        select(Problem)
        .where(Problem.course_id == course_id, Problem.solution_source == "generated")
        .order_by(Problem.id)
    )
    listed: list[ModelWritten] = []
    row: Any
    for row in rows:
        if not _is_model_written(row.solution_source, row.provenance):
            continue
        state = "live"
        if row.quarantined_at is not None:
            pulled = (row.provenance or {}).get("pulled")
            state = f"pulled: {pulled['reason']}" if pulled else "quarantined"
        listed.append(ModelWritten(row.id, row.problem_code, row.concept_id, row.difficulty, state))
    return listed


async def recent_jobs(
    db: AsyncSession, *, course_id: int, limit: int = 20
) -> Sequence[ProblemAuthoringJob]:
    """The course's newest jobs first."""
    rows: ScalarResult[ProblemAuthoringJob] = await db.scalars(
        select(ProblemAuthoringJob)
        .where(ProblemAuthoringJob.course_id == course_id)
        .order_by(ProblemAuthoringJob.id.desc())
        .limit(limit)
    )
    return rows.all()


async def run_preflight(db: AsyncSession, *, course_id: int) -> list[Finding]:
    """What stands between the course and its stages, judged by this process's
    environment. A ``fail`` means no problem would be written, or no problem of
    the course has a step script."""
    missing = await (await db.connection()).run_sync(_missing_tables)
    findings = [
        _check("stage_tables", not missing, "missing: " + ", ".join(missing) if missing else "ok"),
        *_settings_findings(course_id),
        *await _concept_findings(db, course_id),
        Finding(
            "answer_keys",
            "info",
            "not checked here: run python -m scripts.apollo_stage_problems documents "
            "and tick each title",
        ),
    ]
    # The pool counts read scripts and the job counts read the queue.
    if not missing:
        findings += await _pool_findings(db, course_id)
        findings.append(await _job_finding(db, course_id))
    return findings


def _check(name: str, passed: bool, detail: str) -> Finding:
    return Finding(name, "ok" if passed else "fail", detail)


def _missing_tables(connection: Connection) -> list[str]:
    translate = connection.get_execution_options().get("schema_translate_map", {})
    inspector = inspect(connection)
    return [
        f"{table.schema or 'internal'}.{table.name}"
        for table in _STAGE_TABLES
        if not inspector.has_table(table.name, schema=translate.get(table.schema, table.schema))
    ]


def _settings_findings(course_id: int) -> list[Finding]:
    listed = apollo_stages_course_ids()
    authoring = apollo_stages_authoring_course_ids()
    cap = apollo_stages_authoring_daily_usd_cap()
    job = spend.worst_case_job()[0]
    ready = apollo_stages_tables_ready()
    return [
        _check("latch", ready, f"APOLLO_STAGES_TABLES_READY is {'on' if ready else 'off'}"),
        _check("course_listed", course_id in listed, f"stages courses: {sorted(listed)}"),
        Finding("authoring_listed", "ok", f"authoring courses: {sorted(authoring)}")
        if course_id in authoring
        else Finding(
            "authoring_listed",
            "info",
            f"not on the list, so no new problems are written; authoring courses: "
            f"{sorted(authoring)}",
        ),
        _check("daily_cap", cap >= job, f"cap {cap} USD; one job can cost {job} USD"),
    ]


async def _concept_findings(db: AsyncSession, course_id: int) -> list[Finding]:
    """Concepts the writer has little to go on for."""
    ids: ScalarResult[int] = await db.scalars(
        select(Concept.id).where(Concept.course_id == course_id).order_by(Concept.id)
    )
    findings = []
    for concept_id in ids.all():
        # The examples are the ones the writer would get, whatever the difficulty.
        brief = await load_brief(
            db, course_id=course_id, concept_id=concept_id, difficulty=get_args(Difficulty)[0]
        )
        short = [] if brief.description.strip() else ["no description"]
        if len(brief.examples) < _WANTED_EXAMPLES:
            short.append(f"examples={len(brief.examples)}")
        if short:
            detail = f"concept {concept_id}: {'; '.join(short)}"
            findings.append(Finding("concept_material", "warn", detail))
    return findings


async def _pool_findings(db: AsyncSession, course_id: int) -> list[Finding]:
    result: ScalarResult[Problem] = await db.scalars(
        select(Problem).where(
            Problem.course_id == course_id, Problem.tier == 2, Problem.quarantined_at.is_(None)
        )
    )
    rows: Sequence[Any] = result.all()
    scripted = await usable_script_problem_ids(db, rows)
    teachable = Counter((row.concept_id, row.difficulty) for row in rows)
    with_script = Counter((row.concept_id, row.difficulty) for row in rows if row.id in scripted)
    written = Counter(
        (row.concept_id, row.difficulty)
        for row in rows
        if _is_model_written(row.solution_source, row.provenance)
    )
    findings = [
        Finding(
            "pool",
            "info",
            f"concept {key[0]} {key[1]}: teachable={count} scripted={with_script[key]} "
            f"model_written={written[key]}",
        )
        for key, count in sorted(teachable.items())
    ]
    named: Result[Any] = await db.execute(
        select(Concept.id, Concept.display_name).where(Concept.course_id == course_id)
    )
    names = {row.id: row.display_name for row in named}
    findings += [
        Finding(
            "step_scripts",
            "warn",
            f"concept {concept_id} ({names[concept_id]}) {difficulty}: teachable={count}, "
            f"no usable step script; {_WRITE_SCRIPTS}",
        )
        for (concept_id, difficulty), count in sorted(teachable.items())
        if not with_script[concept_id, difficulty]
    ]
    findings += await _material_findings(db, rows)
    if not scripted:
        detail = f"the course has no usable step script; {_WRITE_SCRIPTS}"
        findings.append(Finding("step_scripts", "fail", detail))
    return findings


async def _material_findings(db: AsyncSession, problems: Sequence[Any]) -> list[Finding]:
    """Scripts held back only until a person confirms a course-material value."""
    by_id = {problem.id: problem for problem in problems}
    result: Result[Any] = await db.execute(
        select(
            ProblemStepScript.problem_id,
            ProblemStepScript.solution_fingerprint,
            ProblemStepScript.script,
        )
        .where(ProblemStepScript.problem_id.in_(by_id), ProblemStepScript.status == "usable")
        .order_by(ProblemStepScript.problem_id)
    )
    findings = []
    for problem_id, stored, script in result:
        waiting = unconfirmed_inputs(script)
        if waiting and stored == solution_fingerprint(by_id[problem_id]):
            named = ", ".join(f"step {number} {item['symbol']}" for number, item in waiting)
            detail = (
                f"problem {problem_id} {by_id[problem_id].problem_code}: {named} read from course "
                "material and not confirmed, so the script is not offered; run "
                "python -m scripts.apollo_write_step_scripts confirm-material"
            )
            findings.append(Finding("material_inputs", "warn", detail))
    return findings


async def _job_finding(db: AsyncSession, course_id: int) -> Finding:
    result: Result[Any] = await db.execute(
        select(
            ProblemAuthoringJob.state,
            ProblemAuthoringJob.last_error,
            ProblemAuthoringJob.next_attempt_at,
            ProblemAuthoringJob.created_at,
            ProblemAuthoringJob.lease_expires_at,
        ).where(
            ProblemAuthoringJob.course_id == course_id,
            ProblemAuthoringJob.state.in_(("queued", "processing")),
        )
    )
    open_jobs = result.all()
    now = datetime.now(UTC)
    waiting = []
    # Since when each job has had no worker: a queued one since it fell due, a
    # processing one since its lease ran out.
    unworked = []
    for state, error, due, created, leased_until in open_jobs:
        if state == "processing":
            since = leased_until
        elif due is not None and _aware(due) > now:
            waiting.append(error)
            continue
        else:
            since = due or created
        if since is not None:
            unworked.append(_aware(since))
    paused = waiting.count("concept_paused")
    detail = f"open={len(open_jobs)} deferred={len(waiting) - paused} paused={paused}"
    age = now - min(unworked, default=now)
    if age > _OVERDUE:
        detail += (
            f"; the oldest has waited {int(age.total_seconds() // 60)} minutes, "
            "so the queue is not being worked"
        )
    return Finding("jobs", "warn" if paused or age > _OVERDUE else "info", detail)


def _aware(moment: datetime) -> datetime:
    # SQLite (tests) returns the stored UTC time without its zone.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)
