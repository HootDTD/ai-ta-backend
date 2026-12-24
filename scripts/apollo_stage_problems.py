"""Operate a course's model-written problems: queue, list, pull, restore, retire.

    python -m scripts.apollo_stage_problems COMMAND --course-id N --expect-slug S
    python -m scripts.apollo_stage_problems compare --candidate M:E:T:S --max-usd N --out F

``compare`` takes no course and no database. It makes paid model calls.

Exit status: 0 done, 1 preflight found a failure, 2 refused with nothing written.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.stages.authoring import compare, jobs, preflight, pull, spend
from apollo.stages.model import DIFFICULTIES
from database.models import Course

log = logging.getLogger("apollo_stage_problems")

_RETIRE_ORDER = """\
Retiring a course, in this order (otherwise a picker open queues new problems again):
  1. take the course off APOLLO_STAGES_AUTHORING_COURSE_IDS and restart the web
     process and the worker;
  2. run retire-course;
  3. take the course off APOLLO_STAGES_COURSE_IDS."""


def _positive(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return number


def _candidate(value: str) -> compare.Candidate:
    try:
        model, effort, max_tokens, timeout_s = value.split(":")
        return compare.Candidate(model, effort, _positive(max_tokens), float(timeout_s))
    except ValueError as error:
        raise argparse.ArgumentTypeError("expected MODEL:EFFORT:MAX_TOKENS:TIMEOUT_S") from error


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--course-id", type=int, required=True)
    common.add_argument("--expect-slug", required=True, help="The course's slug, as a guard.")
    common.add_argument("--database-url", help="Async SQLAlchemy URL; default SUPABASE_DB_URL.")

    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    enqueue = commands.add_parser("enqueue", parents=[common], help="Queue new problems.")
    enqueue.add_argument("--concept-id", type=int, required=True)
    enqueue.add_argument("--difficulty", choices=DIFFICULTIES, required=True)
    enqueue.add_argument("--count", type=_positive, default=1)
    commands.add_parser("list", parents=[common], help="Problems, recent jobs and spend.")
    pulled = commands.add_parser("pull", parents=[common], help="Take problems out of the pool.")
    which = pulled.add_mutually_exclusive_group(required=True)
    which.add_argument("--problem-id", type=int)
    which.add_argument("--all-model-written", action="store_true")
    pulled.add_argument("--reason", required=True)
    restore = commands.add_parser("restore", parents=[common], help="Undo pulls made for a reason.")
    restore.add_argument("--reason", required=True)
    restore.add_argument("--problem-id", type=int)
    commands.add_parser(
        "retire-course",
        parents=[common],
        help="End stage sessions, stop jobs, pull model-written problems. See its --help "
        "for the order.",
        description=_RETIRE_ORDER,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands.add_parser("preflight", parents=[common], help="Check the course's setup.")
    commands.add_parser(
        "documents",
        parents=[common],
        help="Titles to tick before switching a course on, likely answer keys marked.",
    )
    compared = commands.add_parser("compare", help="Compare problem writers (paid calls).")
    compared.add_argument(
        "--candidate",
        type=_candidate,
        action="append",
        required=True,
        help="MODEL:EFFORT:MAX_TOKENS:TIMEOUT_S, once per writer.",
    )
    compared.add_argument("--max-usd", type=Decimal, required=True, help="Stop before this.")
    compared.add_argument("--out", type=Path, required=True, help="Results, one JSON per line.")
    compared.add_argument("--smoke", action="store_true", help="The two smoke briefs.")
    return parser


async def _enqueue(db: AsyncSession, args: argparse.Namespace) -> int:
    if not await preflight.concept_in_course(
        db, course_id=args.course_id, concept_id=args.concept_id
    ):
        print(f"concept {args.concept_id} is not in course {args.course_id}; wrote nothing")
        return 2
    queued = await jobs.enqueue(
        db,
        course_id=args.course_id,
        concept_id=args.concept_id,
        difficulty=args.difficulty,
        slots=args.count,
    )
    print(f"queued {queued} of {args.count}; the others were already open")
    return 0


async def _list(db: AsyncSession, args: argparse.Namespace) -> int:
    for problem in await preflight.list_model_written(db, course_id=args.course_id):
        print(
            f"problem {problem.problem_id} {problem.code} concept={problem.concept_id} "
            f"{problem.difficulty} {problem.state}"
        )
    for job in await preflight.recent_jobs(db, course_id=args.course_id):
        check = f" check={job.discard_check}" if job.discard_check else ""
        reason = job.discard_reason or job.last_error
        print(
            f"job {job.id} {job.state} concept={job.concept_id} {job.difficulty} "
            f"cost_usd={job.llm_cost_usd:f}{check}" + (f" reason={reason}" if reason else "")
        )
    spent = await spend.spent_today(db, args.course_id, datetime.now(UTC))
    print(f"spent today: {spent:f} USD")
    return 0


async def _pull(db: AsyncSession, args: argparse.Namespace) -> int:
    if args.all_model_written:
        counts = await pull.pull_model_written(db, course_id=args.course_id, reason=args.reason)
    else:
        one = await pull.pull_problem(
            db, course_id=args.course_id, problem_id=args.problem_id, reason=args.reason
        )
        if one is None:
            print(f"problem {args.problem_id} is not in course {args.course_id}; wrote nothing")
            return 2
        counts = one
    print(f"pulled problems={counts.problems} sessions_ended={counts.sessions}")
    return 0


async def _restore(db: AsyncSession, args: argparse.Namespace) -> int:
    counts = await pull.restore(
        db, course_id=args.course_id, reason=args.reason, problem_id=args.problem_id
    )
    print(f"restored problems={counts.problems}")
    return 0


async def _retire(db: AsyncSession, args: argparse.Namespace) -> int:
    counts = await pull.retire_course(db, course_id=args.course_id)
    print(
        f"retired problems={counts.problems} sessions_ended={counts.sessions} "
        f"jobs_failed={counts.jobs}"
    )
    return 0


async def _preflight(db: AsyncSession, args: argparse.Namespace) -> int:
    findings = await preflight.run_preflight(db, course_id=args.course_id)
    for finding in findings:
        print(f"{finding.status} {finding.name}: {finding.detail}")
    return 1 if any(finding.status == "fail" for finding in findings) else 0


async def _documents(db: AsyncSession, args: argparse.Namespace) -> int:
    for document_id, title, suspect in await preflight.list_documents(db, course_id=args.course_id):
        print(f"[ ] {'LOOKS LIKE KEY' if suspect else '':<14} {document_id:>3} {title}")
    print("Tick each one a student may be quoted. Only titles and upload roles were checked.")
    return 0


async def _compare(args: argparse.Namespace) -> int:
    briefs = compare.SMOKE_BRIEFS if args.smoke else compare.COMPARISON_BRIEFS
    results = await compare.run_comparison(
        args.candidate, briefs, max_usd=args.max_usd, out=args.out
    )
    print(compare.render_report(results, briefs=briefs))
    return 0


_COMMANDS = {
    "enqueue": _enqueue,
    "list": _list,
    "pull": _pull,
    "restore": _restore,
    "retire-course": _retire,
    "preflight": _preflight,
    "documents": _documents,
}


async def _run(args: argparse.Namespace, database_url: str) -> int:
    # SQLite (tests only) has no schemas.
    options = (
        {"execution_options": {"schema_translate_map": {"app": None, "internal": None}}}
        if database_url.startswith("sqlite")
        else {}
    )
    engine = create_async_engine(database_url, pool_pre_ping=True, **options)
    # Host only: enough to catch a run aimed at the wrong database.
    log.info("database host: %s", urlparse(database_url).hostname or "?")
    try:
        async with AsyncSession(engine, expire_on_commit=False) as db:
            course: Any = (
                await db.execute(
                    select(Course.name, Course.slug).where(Course.id == args.course_id)
                )
            ).one_or_none()
            if course is None:
                print(f"course {args.course_id} does not exist; wrote nothing")
                return 2
            print(f"course {args.course_id}: {course.name} ({course.slug})")
            if course.slug != args.expect_slug:
                print(
                    f"course {args.course_id} has slug {course.slug!r}, "
                    f"expected {args.expect_slug!r}; wrote nothing"
                )
                return 2
            status = await _COMMANDS[args.command](db, args)
            await db.commit()
            return status
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    if args.command == "compare":
        return asyncio.run(_compare(args))
    database_url = args.database_url or os.getenv("SUPABASE_DB_URL", "")
    if not database_url:
        print("no database: pass --database-url or set SUPABASE_DB_URL")
        return 2
    return asyncio.run(_run(args, database_url))


if __name__ == "__main__":
    raise SystemExit(main())
