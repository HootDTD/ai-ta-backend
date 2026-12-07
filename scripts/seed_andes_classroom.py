"""Seed the validated Andes node maps as one teachable Apollo course.

The source maps stay outside this repository. They are converted into Apollo's
production ``Problem`` schema before any database write, including construction
of the typed reference graph used by the Done grader.

Usage::

    python -m scripts.seed_andes_classroom --maps-dir PATH --dry-run
    python -m scripts.seed_andes_classroom --maps-dir PATH --database-url URL
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Support both ``python -m scripts...`` and direct execution.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apollo.persistence.models import Concept, Problem  # noqa: E402
from apollo.schemas.problem import Problem as ProblemSchema  # noqa: E402
from database.models import Course, CourseMembership  # noqa: E402

SCHEMA_VERSION = "andes-node-map/v2"
COURSE_NAME = "Andes Physics (MIT demo)"
COURSE_SLUG = "andes-physics-mit-demo"
SUBJECT_SLUG = "physics"
SUBJECT_DISPLAY_NAME = "Physics"
TEACHER_EMAIL = "feller@hoot.test"
STUDENT_EMAIL = "student@hoot.test"
PRODUCTION_PROJECT_REF = "uinkseewnxvumrxksnew"


@dataclass(frozen=True)
class PlannedProblem:
    module: str
    concept_slug: str
    problem_code: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class SeedPlan:
    course_name: str
    course_slug: str
    concepts: tuple[str, ...]
    problems: tuple[PlannedProblem, ...]
    enrollments: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class SeedResult:
    course_id: int
    concept_ids: dict[str, int]
    problem_ids: dict[str, int]
    problem_count: int
    skipped: tuple[str, ...]
    dry_run: bool


def _slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.strip().casefold()).strip("-")
    if not slug:
        raise ValueError(f"cannot derive a slug from {value!r}")
    return slug


def _read_map(path: Path) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"invalid Andes map {path}: {exc}") from exc
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(
            f"{path.name}: schema_version must be {SCHEMA_VERSION!r}, "
            f"got {payload.get('schema_version')!r}"
        )
    for field in ("id", "problem", "module", "statement", "answers", "nodes"):
        if not payload.get(field):
            raise ValueError(f"{path.name}: missing non-empty {field!r}")
    return payload


def _given_values(node_map: dict[str, Any]) -> dict[str, float]:
    givens: dict[str, float] = {}
    for answer in node_map["answers"]:
        for symbol, raw_value in answer.get("givens", {}).items():
            value = float(raw_value)
            if symbol in givens and givens[symbol] != value:
                raise ValueError(f"{node_map['problem']}: conflicting values for given {symbol!r}")
            givens[str(symbol)] = value
    return givens


def _node_content(node: dict[str, Any], *, procedure_order: int | None) -> dict[str, Any]:
    node_type = node["type"]
    name = str(node["name"])
    body = str(node["body"])
    if node_type == "equation":
        # ``symbolic`` is optional in the Andes v2 schema. The explanatory
        # body is still a valid, judgeable reference statement when absent.
        return {"symbolic": str(node.get("symbolic") or body), "label": name}
    if node_type == "condition":
        return {"applies_when": body, "label": name}
    if node_type == "simplification":
        return {"applies_when": body, "transformation": name}
    if node_type == "procedure_step":
        assert procedure_order is not None
        return {
            "action": name,
            "purpose": body,
            "order": procedure_order,
            "uses_equations": [],  # populated after all node types are known
        }
    raise ValueError(f"unsupported Andes node type {node_type!r}")


def map_to_problem(node_map: dict[str, Any]) -> dict[str, Any]:
    """Convert one Andes v2 map to the exact production Problem payload."""
    nodes = sorted(node_map["nodes"], key=lambda item: int(item["step"]))
    node_types = {str(node["id"]): str(node["type"]) for node in nodes}
    procedure_order = 0
    reference_solution: list[dict[str, Any]] = []
    for node in nodes:
        if node["type"] == "procedure_step":
            procedure_order += 1
            proc_order: int | None = procedure_order
        else:
            proc_order = None
        content = _node_content(node, procedure_order=proc_order)
        if node["type"] == "procedure_step":
            content["uses_equations"] = [
                dep for dep in node.get("deps", []) if node_types.get(dep) == "equation"
            ]
        reference_solution.append(
            {
                "step": int(node["step"]),
                "entry_type": str(node["type"]),
                "id": str(node["id"]),
                "content": content,
                "depends_on": list(node.get("deps", [])),
            }
        )

    targets = [
        str(answer.get("solver_var") or answer.get("quantity") or "").strip()
        for answer in node_map["answers"]
    ]
    target_unknown = ", ".join(dict.fromkeys(target for target in targets if target))
    payload = {
        "id": str(node_map["id"]),
        "concept_id": _slug(str(node_map["module"])),
        "difficulty": "standard",
        "problem_text": str(node_map["statement"]["text"]),
        "given_values": _given_values(node_map),
        "target_unknown": target_unknown,
        "reference_solution": reference_solution,
        # Preserve the sanitized research payload verbatim. Apollo's student
        # browse/session responses do not expose payload_extra; graders and
        # future analysis retain topics, KC ids, subtopics, misconceptions,
        # empirical/structural weights, evidence, and review metadata.
        "andes": node_map,
    }
    validated = ProblemSchema.model_validate(payload)
    validated.to_kg_graph(attempt_id=0)  # validates every typed node content shape
    return payload


def build_plan(maps_dir: str | Path) -> SeedPlan:
    root = Path(maps_dir)
    if not root.is_dir():
        raise ValueError(f"maps directory does not exist: {root}")
    paths = sorted(root.glob("*.json"))
    if not paths:
        raise ValueError(f"no JSON maps found in {root}")

    problems: list[PlannedProblem] = []
    seen_codes: set[str] = set()
    for path in paths:
        node_map = _read_map(path)
        problem_code = str(node_map["id"])
        if problem_code in seen_codes:
            raise ValueError(f"duplicate Andes problem id {problem_code!r}")
        seen_codes.add(problem_code)
        module = str(node_map["module"])
        problems.append(
            PlannedProblem(
                module=module,
                concept_slug=_slug(module),
                problem_code=problem_code,
                payload=map_to_problem(node_map),
            )
        )

    concepts = tuple(sorted({problem.concept_slug for problem in problems}))
    return SeedPlan(
        course_name=COURSE_NAME,
        course_slug=COURSE_SLUG,
        concepts=concepts,
        problems=tuple(problems),
        enrollments=((TEACHER_EMAIL, "teacher"), (STUDENT_EMAIL, "student")),
    )


def plan_summary(plan: SeedPlan) -> dict[str, Any]:
    return {
        "course": {"name": plan.course_name, "slug": plan.course_slug},
        "concepts": list(plan.concepts),
        "problems": [
            {
                "problem_code": problem.problem_code,
                "module": problem.module,
                "concept_slug": problem.concept_slug,
                "reference_steps": len(problem.payload["reference_solution"]),
            }
            for problem in plan.problems
        ],
        "problem_count": len(plan.problems),
        "enrollments": [{"email": email, "role": role} for email, role in plan.enrollments],
    }


def _guard_database_url(database_url: str) -> str:
    if PRODUCTION_PROJECT_REF in database_url.casefold():
        raise ValueError("refusing to seed the production Supabase project")
    url = make_url(database_url)
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+asyncpg")
    return url.render_as_string(hide_password=False)


async def _upsert_course(session: AsyncSession, plan: SeedPlan) -> Course:
    course = (
        await session.execute(select(Course).where(Course.slug == plan.course_slug))
    ).scalar_one_or_none()
    if course is None:
        course = Course(slug=plan.course_slug, name=plan.course_name, subject_name="Physics")
        session.add(course)
    course_row: Any = course  # legacy Column declarations predate SQLAlchemy Mapped typing
    course_row.name = plan.course_name
    course_row.subject_name = "Physics"
    course_row.metadata_ = {
        "source": SCHEMA_VERSION,
        "demo": "MIT Andes",
        "problem_count": len(plan.problems),
    }
    await session.flush()
    return course


async def _upsert_concept(
    session: AsyncSession, *, course_id: int, slug: str, display_name: str
) -> Concept:
    concept = (
        await session.execute(
            select(Concept).where(
                Concept.course_id == course_id,
                Concept.subject_slug == SUBJECT_SLUG,
                Concept.slug == slug,
            )
        )
    ).scalar_one_or_none()
    if concept is None:
        concept = Concept(course_id=course_id, subject_slug=SUBJECT_SLUG, slug=slug)
        session.add(concept)
    concept_row: Any = concept
    concept_row.subject_display_name = SUBJECT_DISPLAY_NAME
    concept_row.display_name = display_name
    concept_row.description = f"Andes physics module: {display_name}"
    await session.flush()
    return concept


async def _upsert_problem(
    session: AsyncSession,
    *,
    course_id: int,
    concept_id: int,
    planned: PlannedProblem,
) -> Problem:
    # Course-wide lookup keeps reruns idempotent even if a map is reassigned to
    # another module: the existing row moves instead of duplicating.
    problem = (
        await session.execute(
            select(Problem).where(
                Problem.course_id == course_id,
                Problem.problem_code == planned.problem_code,
            )
        )
    ).scalar_one_or_none()
    if problem is None:
        problem = Problem.from_pydantic_payload(
            planned.payload,
            course_id=course_id,
            concept_id=concept_id,
            tier=2,
            solution_source="authored",
            provenance={"source": "authored", "format": SCHEMA_VERSION},
        )
        session.add(problem)
    else:
        problem_row: Any = problem
        problem_row.concept_id = concept_id
        problem.apply_pydantic_payload(planned.payload)
        problem_row.tier = 2
        problem_row.solution_source = "authored"
        problem_row.provenance = {"source": "authored", "format": SCHEMA_VERSION}
        problem_row.quarantined_at = None
    await session.flush()
    return problem


async def _resolve_user_id(session: AsyncSession, email: str) -> str:
    user_id = (
        await session.execute(
            text("SELECT id::text FROM auth.users WHERE lower(email) = lower(:email)"),
            {"email": email},
        )
    ).scalar_one_or_none()
    if user_id is None:
        raise RuntimeError(f"required TEST user does not exist: {email}")
    return str(user_id)


async def _upsert_membership(
    session: AsyncSession, *, user_id: str, course_id: int, role: str
) -> None:
    membership = await session.get(CourseMembership, (user_id, course_id))
    if membership is None:
        membership = CourseMembership(user_id=user_id, course_id=course_id, role=role)
        session.add(membership)
    else:
        membership_row: Any = membership
        membership_row.role = role
    await session.flush()


async def seed(
    database_url: str,
    *,
    maps_dir: str | Path,
    dry_run: bool = False,
) -> SeedResult:
    plan = build_plan(maps_dir)
    engine = create_async_engine(_guard_database_url(database_url))
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    try:
        async with session_factory() as session:
            course = await _upsert_course(session, plan)
            course_id = int(course.id)
            module_names = {problem.concept_slug: problem.module for problem in plan.problems}
            concept_ids: dict[str, int] = {}
            for slug in plan.concepts:
                concept = await _upsert_concept(
                    session,
                    course_id=course_id,
                    slug=slug,
                    display_name=module_names[slug],
                )
                concept_ids[slug] = int(concept.id)

            problem_ids: dict[str, int] = {}
            for planned in plan.problems:
                problem = await _upsert_problem(
                    session,
                    course_id=course_id,
                    concept_id=concept_ids[planned.concept_slug],
                    planned=planned,
                )
                problem_ids[planned.problem_code] = int(problem.id)

            for email, role in plan.enrollments:
                user_id = await _resolve_user_id(session, email)
                await _upsert_membership(session, user_id=user_id, course_id=course_id, role=role)

            if dry_run:
                await session.rollback()
            else:
                await session.commit()
            return SeedResult(
                course_id=course_id,
                concept_ids=concept_ids,
                problem_ids=problem_ids,
                problem_count=len(problem_ids),
                skipped=(),
                dry_run=dry_run,
            )
    finally:
        await engine.dispose()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--maps-dir", required=True, help="directory of Andes v2 JSON maps")
    parser.add_argument(
        "--database-url",
        help="async Postgres URL (defaults to SUPABASE_DB_URL, then DATABASE_URL)",
    )
    parser.add_argument("--dry-run", action="store_true", help="validate and print the plan")
    args = parser.parse_args(argv)

    try:
        plan = build_plan(args.maps_dir)
        if args.dry_run:
            print(json.dumps(plan_summary(plan), indent=2, sort_keys=True))
            return 0
        database_url = (
            args.database_url or os.environ.get("SUPABASE_DB_URL") or os.environ.get("DATABASE_URL")
        )
        if not database_url:
            parser.error("pass --database-url or set SUPABASE_DB_URL/DATABASE_URL")
        result = asyncio.run(seed(database_url, maps_dir=args.maps_dir))
        print(json.dumps(asdict(result), indent=2, sort_keys=True))
        return 0
    except (RuntimeError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
