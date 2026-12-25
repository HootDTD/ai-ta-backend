"""Write Hoot's step scripts for a course's hand-written problems (live model calls).

    python -m scripts.apollo_write_step_scripts write --course-id N --expect-slug S \\
        [--problem-id P] [--force] [--max-usd 5.00] [--dry-run]
    python -m scripts.apollo_write_step_scripts mark-unusable --course-id N \\
        --expect-slug S --problem-id P --reason TEXT
    python -m scripts.apollo_write_step_scripts confirm-material --course-id N \\
        --expect-slug S --problem-id P [--sha SHA]

A script with a value read from course material is not offered until a person
has confirmed it: ``confirm-material`` shows the values, and records them as
confirmed when run again with the ``--sha`` it printed.

Exit status: 0 done, 1 a problem ended in error, 2 refused with nothing written.
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
from decimal import Decimal
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apollo.stages import script_store
from database.models import Course

log = logging.getLogger("apollo_write_step_scripts")


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--course-id", type=int, required=True)
    common.add_argument("--expect-slug", required=True, help="The course's slug, as a guard.")
    common.add_argument("--database-url", help="Async SQLAlchemy URL; default SUPABASE_DB_URL.")

    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n", 1)[0])
    commands = parser.add_subparsers(dest="command", required=True)
    write = commands.add_parser("write", parents=[common], help="Write the missing scripts.")
    write.add_argument("--problem-id", type=int)
    write.add_argument(
        "--force", action="store_true", help="Rewrite current scripts too, withdrawn ones included."
    )
    write.add_argument("--max-usd", type=float, default=5.0)
    write.add_argument("--dry-run", action="store_true", help="List the problems; no model call.")
    mark = commands.add_parser("mark-unusable", parents=[common], help="Withdraw a script.")
    mark.add_argument("--problem-id", type=int, required=True)
    mark.add_argument("--reason", required=True)
    confirm = commands.add_parser(
        "confirm-material", parents=[common], help="Show or confirm course-material values."
    )
    confirm.add_argument("--problem-id", type=int, required=True)
    confirm.add_argument("--sha", help="The sha printed with the values you checked.")
    return parser


def _line(line: script_store.ProblemReport) -> str:
    reason = f" reason={line.reason}" if line.reason else ""
    return (
        f"problem {line.problem_id} {line.code}: {line.outcome} steps={line.steps} "
        f"residual={line.residual_checked}/{line.residual_not_checkable} "
        f"excerpts={line.excerpts} calls={line.calls} cost_usd={line.cost_usd:f}{reason}"
    )


async def _nothing_to_write(db: AsyncSession, course_id: int) -> None:
    count = await script_store.count_teachable_problems(db, course_id)
    print(f"no problem to write; the course has {count} tier-2 problems")


async def _write(args: argparse.Namespace, sessions: async_sessionmaker[AsyncSession]) -> int:
    if args.dry_run:
        async with sessions() as db:
            problems = await script_store.problems_to_write(
                db, args.course_id, problem_id=args.problem_id, force=args.force
            )
            for problem in problems:
                print(f"problem {problem.id} {problem.problem_code}")
            if not problems:
                await _nothing_to_write(db, args.course_id)
            else:
                noun = "problem" if len(problems) == 1 else "problems"
                print(f"{len(problems)} {noun} would be written")
        return 0
    report = await script_store.write_course_scripts(
        sessions,
        args.course_id,
        problem_id=args.problem_id,
        force=args.force,
        max_usd=Decimal(str(args.max_usd)),
    )
    for line in report.problems:
        print(_line(line))
    if not report.problems and not report.stopped_by_budget:
        async with sessions() as db:
            await _nothing_to_write(db, args.course_id)
    print(f"total cost_usd={report.total_cost_usd:f}")
    if report.stopped_by_budget:
        print(f"stopped: the budget of {args.max_usd} USD is spent")
    return 1 if any(line.outcome == "error" for line in report.problems) else 0


async def _confirm(args: argparse.Namespace, sessions: async_sessionmaker[AsyncSession]) -> int:
    async with sessions() as db:
        sha, waiting = await script_store.confirm_material(
            db, problem_id=args.problem_id, course_id=args.course_id, sha=args.sha
        )
        await db.commit()
    if not waiting:
        print(f"problem {args.problem_id} has no course-material value to confirm; wrote nothing")
        return 2
    for number, item in waiting:
        source = item["source"]
        print(
            f"step {number} {item['symbol']} = {item.get('value')} {item.get('unit') or ''} "
            f"(document {source.get('doc_id')}: {source.get('note')})"
        )
    if args.sha is None:
        print(f"check each value against its document, then rerun with --sha {sha}")
    elif args.sha != sha:
        print("the script has changed since those values were shown; wrote nothing")
        return 2
    else:
        print(f"problem {args.problem_id}: confirmed")
    return 0


async def _run(args: argparse.Namespace, database_url: str) -> int:
    # SQLite (tests only) has no schemas.
    options = (
        {"execution_options": {"schema_translate_map": {"app": None, "internal": None}}}
        if database_url.startswith("sqlite")
        else {}
    )
    engine = create_async_engine(database_url, pool_pre_ping=True, **options)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    # Host only: enough to catch a run aimed at the wrong database.
    log.info("database host: %s", urlparse(database_url).hostname or "?")
    try:
        async with sessions() as db:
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
        if args.command == "write":
            return await _write(args, sessions)
        if args.command == "confirm-material":
            return await _confirm(args, sessions)
        async with sessions() as db:
            if not await script_store.mark_unusable(
                db, problem_id=args.problem_id, course_id=args.course_id, reason=args.reason
            ):
                print(f"problem {args.problem_id} is not in course {args.course_id}; wrote nothing")
                return 2
            await db.commit()
        print(f"problem {args.problem_id} marked unusable")
        return 0
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    database_url = args.database_url or os.getenv("SUPABASE_DB_URL", "")
    if not database_url:
        print("no database: pass --database-url or set SUPABASE_DB_URL")
        return 2
    return asyncio.run(_run(args, database_url))


if __name__ == "__main__":
    raise SystemExit(main())
