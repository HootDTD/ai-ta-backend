"""Seeder: ingest the filesystem concept registry into Postgres.

Walks `apollo/subjects/<subject>/concepts/<concept>/...` and writes target
``app.concepts`` and ``app.problems`` rows. Subject directory labels are folded
directly into each concept.

Idempotent: re-running updates existing rows, concepts keyed by
(course_id, subject_slug, slug) and problems by (course_id, concept_id,
problem_code).

Usage:
    python -m scripts.seed_apollo_concept_registry [--dry-run]
    python -m scripts.seed_apollo_concept_registry \
        --subject-slug calculus_2 --course-id <id> [--dry-run]
    python -m scripts.seed_apollo_concept_registry \
        --pack-dir /path/to/subject --course-id 123 [--dry-run]

``--pack-dir`` is the safe path for private course material. It accepts one
subject folder whose children start at ``concepts/`` and always requires an
explicit, already-existing course. Course packs must live outside this public
git checkout.

Target course. A bare run is the legacy whole-registry walk: every in-repo
subject that is NOT course-pinned goes into ``MIN(app.courses.id)``. A subject
listed in ``_COURSE_PINNED_SUBJECTS`` belongs to exactly one course, whether it
is read from the registry or from ``--pack-dir``, and that course takes no other
subject. The seeder never creates a course.

This is a one-shot data-import tool. It IS allowed to know specific
subject/concept slugs because it's reading them off disk; the runtime
(handlers, parser, coverage, misconception inference) only ever sees
concept_id (FK BIGINT). After running this, the on-disk files become
deletable.
"""

from __future__ import annotations

import argparse
import asyncio
import copy
import json
import logging
import math
import sys
from pathlib import Path
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Make the package importable when run as `python -m scripts....`
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from apollo.persistence.learner_model_seed import validate_reference_graph  # noqa: E402
from apollo.persistence.models import Concept, Problem  # noqa: E402
from apollo.provisioning.concept_match import norm_slug  # noqa: E402
from apollo.provisioning.problem_hash import problem_dup_hash  # noqa: E402
from apollo.provisioning.promotion_lint import (  # noqa: E402
    ALL_PROMOTION_GATES,
    PromotionVerified,
    run_promotion_lint,
)
from apollo.schemas.problem import Problem as ProblemSchema  # noqa: E402
from database.models import Course  # noqa: E402

_LOG = logging.getLogger(__name__)
_REGISTRY_ROOT = Path(__file__).resolve().parents[1] / "apollo" / "subjects"
_CHECKOUT_ROOT = Path(__file__).resolve().parents[1]


# subject slug -> slug of the ONE course it may be seeded into. A pinned
# subject is never part of the legacy MIN(course id) walk: that walk would put
# it into whatever course happens to have the lowest id.
_COURSE_PINNED_SUBJECTS: dict[str, str] = {
    "intermediate_micro": "econ-50-intermediate-microeconomics",
}


class SeedInputError(RuntimeError):
    """The requested external pack or target course is unsafe or invalid."""


class PackValidationError(SeedInputError):
    """One or more external-pack problems failed pre-write validation."""


class SeedTargetError(SeedInputError):
    """The requested subject/course combination must not be seeded."""


def check_course_pin(*, subject_slug: str | None, course_id: int, course_slug: str | None) -> None:
    """Raise ``SeedTargetError`` unless the course may take the subject.

    The pin works both ways: a pinned subject goes only into its course, and a
    course that a subject is pinned to takes nothing else from the seed scripts
    (``subject_slug=None`` stands for the legacy walk's unpinned subjects).
    """
    # Spelling-insensitive, like the premade seeder's own slug matching:
    # "Intermediate-Micro" must not walk past the pin.
    pinned_slug = _COURSE_PINNED_SUBJECTS.get(norm_slug(subject_slug)) if subject_slug else None
    if pinned_slug is not None:
        if course_slug != pinned_slug:
            raise SeedTargetError(
                f"subject '{subject_slug}' is pinned to course '{pinned_slug}', "
                f"but course id {course_id} is '{course_slug}'"
            )
        return
    reserved = sorted(s for s, c in _COURSE_PINNED_SUBJECTS.items() if c == course_slug)
    if reserved:
        raise SeedTargetError(
            f"course id {course_id} ('{course_slug}') is reserved for subject "
            f"{', '.join(reserved)}; refusing to seed "
            f"{subject_slug or 'the unpinned registry'} into it"
        )


async def assert_course_accepts_subject(
    session: AsyncSession, *, subject_slug: str, course_id: int
) -> None:
    """The pin check for seed scripts that are handed a course id.

    A course that does not exist is left to the caller's own write to reject.
    """
    course_slug = (
        await session.execute(select(Course.slug).where(Course.id == course_id))
    ).scalar_one_or_none()
    check_course_pin(subject_slug=subject_slug, course_id=course_id, course_slug=course_slug)


async def _resolve_target_course(
    session: AsyncSession,
    *,
    subject_slug: str | None,
    course_id: int | None,
) -> int:
    """Return the course id to seed into, or raise ``SeedTargetError``.

    Never creates a course. ``subject_slug=None`` is the legacy whole-registry
    walk (course-pinned subjects are filtered out by the caller) and resolves
    ``MIN(app.courses.id)``; it refuses an explicit ``course_id`` so the whole
    registry cannot be poured into an arbitrary course, and it refuses a lowest
    course that is reserved for a pinned subject.
    """
    if subject_slug is None:
        if course_id is not None:
            raise SeedTargetError("--course-id needs --subject-slug")
        bootstrap = (await session.execute(select(func.min(Course.id)))).scalar_one_or_none()
        if bootstrap is None:
            raise SeedTargetError("seed a course before the concept registry")
        lowest_slug = (
            await session.execute(select(Course.slug).where(Course.id == bootstrap))
        ).scalar_one_or_none()
        check_course_pin(subject_slug=None, course_id=int(bootstrap), course_slug=lowest_slug)
        return int(bootstrap)

    pinned_slug = _COURSE_PINNED_SUBJECTS.get(norm_slug(subject_slug))
    if course_id is None:
        if pinned_slug is not None:
            raise SeedTargetError(
                f"subject '{subject_slug}' is pinned to course '{pinned_slug}'; "
                "pass that course's id with --course-id"
            )
        lowest = await _resolve_target_course(session, subject_slug=None, course_id=None)
        _LOG.info("subject=%s defaults to the lowest course id=%s", subject_slug, lowest)
        return lowest

    found_slug = (
        await session.execute(select(Course.slug).where(Course.id == course_id))
    ).scalar_one_or_none()
    if found_slug is None:
        raise SeedTargetError(
            f"course id {course_id} does not exist; create the course first "
            "(this seeder never creates one)"
        )
    check_course_pin(subject_slug=subject_slug, course_id=course_id, course_slug=found_slug)
    if pinned_slug is not None:
        # The pin stops the seed scripts adding another subject here; it cannot
        # see rows that got in some other way, so say so and carry on.
        others = sorted(
            (
                await session.execute(
                    select(Concept.subject_slug)
                    .where(Concept.course_id == course_id)
                    .where(Concept.subject_slug != subject_slug)
                    .distinct()
                )
            )
            .scalars()
            .all()
        )
        if others:
            _LOG.warning(
                "seed_target_course_holds_other_subjects course_id=%s subjects=%s",
                course_id,
                others,
            )
    return int(course_id)


def _read_json(path: Path) -> Any:
    if not path.is_file():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _read_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _human_name(slug: str) -> str:
    return slug.replace("_", " ").title()


async def _upsert_concept(
    session: AsyncSession,
    *,
    course_id: int,
    subject_slug: str,
    slug: str,
    payloads: dict[str, Any],
) -> int:
    row = (
        await session.execute(
            select(Concept)
            .where(Concept.course_id == course_id)
            .where(Concept.subject_slug == subject_slug)
            .where(Concept.slug == slug)
        )
    ).scalar_one_or_none()

    if row is None:
        row = Concept(
            course_id=course_id,
            subject_slug=subject_slug,
            subject_display_name=_human_name(subject_slug),
            slug=slug,
            display_name=_human_name(slug),
        )
        session.add(row)

    row.display_name = _human_name(slug)  # type: ignore[assignment]
    symbol_payload = dict(payloads["canonical_symbols"] or {})
    row.canonical_symbols = list(symbol_payload.pop("symbols", []))  # type: ignore[assignment]
    row.symbol_metadata = symbol_payload  # type: ignore[assignment]
    row.normalization_map = payloads["normalization_map"]
    row.parser_prompt_template = payloads["parser_prompt_template"]
    row.solver_config = payloads["solver_hints"]
    forbidden = payloads["forbidden_named_laws"] or {}
    row.forbidden_named_laws = cast(  # type: ignore[assignment]
        Any,
        (
            [str(item) for values in forbidden.values() for item in values]
            if isinstance(forbidden, dict)
            else list(forbidden)
        ),
    )

    await session.flush()
    return cast(int, row.id)


async def _upsert_problem(
    session: AsyncSession,
    *,
    concept_id: int,
    course_id: int,
    problem_code: str,
    difficulty: str,
    payload: dict[str, Any],
) -> None:
    # ``answer_check`` is authoring-only verification evidence. Unknown top-level
    # keys otherwise land in Problem.payload_extra, so remove it on both paths.
    database_payload = {key: value for key, value in payload.items() if key != "answer_check"}
    row = (
        await session.execute(
            select(Problem)
            .where(Problem.course_id == course_id)
            .where(Problem.concept_id == concept_id)
            .where(Problem.problem_code == problem_code)
        )
    ).scalar_one_or_none()

    if row is None:
        row = Problem.from_pydantic_payload(
            database_payload,
            course_id=course_id,
            concept_id=concept_id,
            # EXPLICIT: ORM default=2 but SQL server_default=1; never inherit the trap.
            tier=2,
        )
        session.add(row)
    else:
        row.apply_pydantic_payload(database_payload)


def _parse_answer_check(graph: dict[str, Any]) -> tuple[int | float, list[str]] | None:
    """Return validated authoring-only solve evidence, when present."""
    if "answer_check" not in graph:
        return None
    answer_check = graph["answer_check"]
    if not isinstance(answer_check, dict) or set(answer_check) != {"value", "helpers"}:
        raise ValueError("must be an object with exactly 'value' and 'helpers'")
    value = answer_check["value"]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("'value' must be a finite number")
    helpers = answer_check["helpers"]
    if not isinstance(helpers, list) or any(
        not isinstance(helper, str) or not helper.strip() for helper in helpers
    ):
        raise ValueError("'helpers' must be a list of non-empty equation strings")
    return value, helpers


def _answer_check_graph(
    graph: dict[str, Any], value: int | float, helpers: list[str]
) -> dict[str, Any]:
    """Add answer-check equations to a deep copy for linting only."""
    checked = copy.deepcopy(graph)
    steps = checked.get("reference_solution")
    paths = checked.get("declared_paths")
    if not isinstance(steps, list) or not (
        isinstance(paths, list) and paths and isinstance(paths[0], list)
    ):
        raise ValueError("requires a reference_solution list and at least one declared path")

    used_ids = {step.get("id") for step in steps if isinstance(step, dict)}
    numeric_steps = [step.get("step") for step in steps if isinstance(step, dict)]
    next_step = max((step for step in numeric_steps if isinstance(step, int)), default=0) + 1
    helper_ids: list[str] = []
    equations = [*helpers, f"{checked.get('target_unknown', '')} = {value}"]
    for index, equation in enumerate(equations):
        base_id = f"answer_check_{index}"
        step_id = base_id
        suffix = 1
        while step_id in used_ids:
            step_id = f"{base_id}_{suffix}"
            suffix += 1
        used_ids.add(step_id)
        is_answer = index == len(equations) - 1
        steps.append(
            {
                "step": next_step + index,
                "id": step_id,
                "entry_type": "equation",
                "entity_key": f"eq.{step_id}",
                "depends_on": [],
                "content": {
                    "symbolic": equation,
                    "label": "final answer" if is_answer else "answer-check helper",
                },
            }
        )
        paths[0].append(step_id)
        if not is_answer:
            helper_ids.append(step_id)

    if helper_ids:
        for step in steps:
            if isinstance(step, dict) and step.get("entry_type") == "procedure_step":
                content = step.get("content")
                if isinstance(content, dict):
                    uses = content.get("uses_equations")
                    if isinstance(uses, list):
                        uses.extend(helper_ids)
    return checked


def _scan_registry() -> list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]]:
    """Walk the filesystem registry. Returns
    [(subject_slug, concept_slug, payloads_dict, problems_list)].

    Errors out loudly if a required file is missing — a partially-populated
    concept row would be worse than a clear failure.
    """
    out: list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]] = []
    for subject_dir in sorted(_REGISTRY_ROOT.iterdir()):
        if not subject_dir.is_dir() or subject_dir.name.startswith(("_", ".")):
            continue
        concepts_root = subject_dir / "concepts"
        if not concepts_root.is_dir():
            continue
        for concept_dir in sorted(concepts_root.iterdir()):
            if not concept_dir.is_dir() or concept_dir.name.startswith("."):
                continue
            payloads = {
                "canonical_symbols": _read_json(concept_dir / "canonical_symbols.json"),
                "normalization_map": _read_json(concept_dir / "normalization_map.json"),
                "parser_prompt_template": _read_text(concept_dir / "parser_prompt_template.md"),
                "solver_hints": _read_json(concept_dir / "solver_hints.json"),
                "forbidden_named_laws": _read_json(concept_dir / "forbidden_named_laws.json"),
                "concept_dag": _read_json(concept_dir / "concept_dag.json"),
            }
            problems_dir = concept_dir / "problems"
            problems: list[dict[str, Any]] = []
            if problems_dir.is_dir():
                for p in sorted(problems_dir.glob("problem_*.json")):
                    payload = json.loads(p.read_text(encoding="utf-8"))
                    problems.append(
                        {
                            "code": payload.get("id") or p.stem,
                            "difficulty": payload.get("difficulty", "intro"),
                            "payload": payload,
                        }
                    )
            out.append((subject_dir.name, concept_dir.name, payloads, problems))
    return out


def _external_pack_dir(path: str | Path) -> Path:
    """Resolve and safety-check an external subject-pack directory."""
    pack_dir = Path(path).expanduser().resolve()
    if pack_dir.is_relative_to(_CHECKOUT_ROOT):
        raise SeedInputError(
            f"--pack-dir resolves inside this public git checkout ({pack_dir}); "
            "course content must stay outside the repository"
        )
    if not pack_dir.is_dir():
        raise SeedInputError(f"--pack-dir is not a directory: {pack_dir}")
    if not (pack_dir / "concepts").is_dir():
        raise SeedInputError(f"--pack-dir must contain a concepts/ directory: {pack_dir}")
    return pack_dir


def _scan_pack(
    pack_dir: Path, subject_slug: str
) -> list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]]:
    """Read one already-resolved subject pack using the registry disk schema."""
    discovered: list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]] = []
    for concept_dir in sorted((pack_dir / "concepts").iterdir()):
        if not concept_dir.is_dir() or concept_dir.name.startswith("."):
            continue
        payloads = {
            "canonical_symbols": _read_json(concept_dir / "canonical_symbols.json"),
            "normalization_map": _read_json(concept_dir / "normalization_map.json"),
            "parser_prompt_template": _read_text(concept_dir / "parser_prompt_template.md"),
            "solver_hints": _read_json(concept_dir / "solver_hints.json"),
            "forbidden_named_laws": _read_json(concept_dir / "forbidden_named_laws.json"),
            "concept_dag": _read_json(concept_dir / "concept_dag.json"),
        }
        problems: list[dict[str, Any]] = []
        problems_dir = concept_dir / "problems"
        if problems_dir.is_dir():
            for problem_path in sorted(problems_dir.glob("problem_*.json")):
                try:
                    payload = json.loads(problem_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError) as exc:
                    payload = {"__load_error__": str(exc)}
                problems.append(
                    {
                        "code": payload.get("id") or problem_path.stem,
                        "difficulty": payload.get("difficulty", "intro"),
                        "payload": payload,
                        "path": problem_path,
                    }
                )
        discovered.append((subject_slug, concept_dir.name, payloads, problems))
    if not discovered:
        raise SeedInputError(f"no concept directories found under {pack_dir / 'concepts'}")
    return discovered


def _validate_pack(
    discovered: list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]],
) -> dict[str, int]:
    """Validate every problem with the production schema and promotion lint.

    The existing lint API is pure: none of its nine gates requires a database or
    LLM, so no gate is skipped. Failures are accumulated before being raised.
    """
    failures: list[str] = []
    hashes: set[str] = set()
    problem_count = 0
    for _, concept_slug, payloads, problems in discovered:
        symbols_payload = payloads["canonical_symbols"]
        symbols = (
            set(symbols_payload.get("symbols", [])) if isinstance(symbols_payload, dict) else set()
        )
        normalization = payloads["normalization_map"]
        if not isinstance(normalization, dict):
            normalization = {}
        for problem in problems:
            problem_count += 1
            label = str(problem.get("path", f"{concept_slug}/{problem['code']}"))
            graph = problem["payload"]
            if "__load_error__" in graph:
                failures.append(f"{label}: JSON: {graph['__load_error__']}")
                continue
            try:
                parsed = ProblemSchema.model_validate(graph)
            except Exception as exc:  # noqa: BLE001 - aggregate all schema failures
                failures.append(f"{label}: production Problem schema: {exc}")
                continue
            reference = validate_reference_graph(graph)
            if not reference.ok:
                failures.append(f"{label}: reference graph: {'; '.join(reference.errors)}")
            original_result = run_promotion_lint(
                graph,
                canonical_symbols=symbols,
                normalization_map=normalization,
                existing_problem_hashes=hashes,
                active_gates=ALL_PROMOTION_GATES,
            )
            if not original_result.ok:
                failures.append(f"{label}: {original_result.diagnostic}")

            try:
                answer_check = _parse_answer_check(graph)
            except ValueError as exc:
                failures.append(f"{label}: answer_check: {exc}")
                answer_check = None

            if "answer_check" in graph:
                if answer_check is not None:
                    try:
                        checked_graph = _answer_check_graph(graph, *answer_check)
                    except ValueError as exc:
                        failures.append(f"{label}: answer_check: {exc}")
                    else:
                        checked_result = run_promotion_lint(
                            checked_graph,
                            canonical_symbols=symbols,
                            normalization_map=normalization,
                            existing_problem_hashes=hashes,
                            active_gates=ALL_PROMOTION_GATES,
                        )
                        if not isinstance(checked_result, PromotionVerified):
                            diagnostic = checked_result.diagnostic or (
                                "gate 9 did not run to a verified result"
                            )
                            failures.append(f"{label}: answer_check: {diagnostic}")
            elif not isinstance(original_result, PromotionVerified):
                failures.append(f"{label}: gate 9 did not run to a verified result")
            hashes.add(problem_dup_hash(parsed))
    if failures:
        lines = [f"external pack validation failed ({len(failures)} failure(s)); wrote nothing:"]
        lines.extend(f"- {failure}" for failure in failures)
        raise PackValidationError("\n".join(lines))
    return {"problems": problem_count, "gates_run": len(ALL_PROMOTION_GATES), "gates_skipped": 0}


def _select_subjects(
    discovered: list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]],
    subject_slug: str | None,
) -> list[tuple[str, str, dict[str, Any], list[dict[str, Any]]]]:
    """Narrow the registry walk: one subject when named, else every subject
    that is not course-pinned."""
    if subject_slug is None:
        skipped = sorted({s for s, *_ in discovered if s in _COURSE_PINNED_SUBJECTS})
        if skipped:
            _LOG.info("seed_skipped_course_pinned_subjects subjects=%s", skipped)
        return [entry for entry in discovered if entry[0] not in _COURSE_PINNED_SUBJECTS]
    selected = [entry for entry in discovered if entry[0] == subject_slug]
    if not selected:
        raise SeedTargetError(f"no concepts on disk for subject '{subject_slug}'")
    return selected


async def seed(
    database_url: str,
    *,
    dry_run: bool = False,
    subject_slug: str | None = None,
    course_id: int | None = None,
) -> dict[str, int]:
    """Run the seeder. Returns a small stats dict for logging.

    A bare call is the legacy walk (every non-pinned subject into the lowest
    course id). ``subject_slug`` narrows to one subject; ``course_id`` names its
    course and is required for a course-pinned subject.
    """
    engine_options = (
        {"execution_options": {"schema_translate_map": {"app": None, "internal": None}}}
        if database_url.startswith("sqlite")
        else {}
    )
    # Before the engine exists, so an unknown subject leaves nothing to dispose.
    discovered = _select_subjects(_scan_registry(), subject_slug)
    engine = create_async_engine(database_url, **engine_options)
    Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    stats = {"subjects": 0, "concepts": 0, "problems": 0}

    async with Session() as session:
        try:
            bootstrap_space_id = await _resolve_target_course(
                session, subject_slug=subject_slug, course_id=course_id
            )
        except SeedTargetError:
            await engine.dispose()
            raise
        _LOG.info(
            "seed_target course_id=%s subject=%s concepts=%s",
            bootstrap_space_id,
            subject_slug or "<all unpinned>",
            len(discovered),
        )
        for found_subject, concept_slug, payloads, problems in discovered:
            stats["subjects"] += 1
            concept_id = await _upsert_concept(
                session,
                course_id=int(bootstrap_space_id),
                subject_slug=found_subject,
                slug=concept_slug,
                payloads=payloads,
            )
            stats["concepts"] += 1
            for prob in problems:
                await _upsert_problem(
                    session,
                    concept_id=concept_id,
                    course_id=int(bootstrap_space_id),
                    problem_code=prob["code"],
                    difficulty=prob["difficulty"],
                    payload=prob["payload"],
                )
                stats["problems"] += 1

        if dry_run:
            await session.rollback()
            _LOG.info("seed_dry_run", extra={"stats": stats})
        else:
            await session.commit()
            _LOG.info("seed_committed", extra={"stats": stats})

    await engine.dispose()
    return stats


async def seed_external_pack(
    database_url: str,
    *,
    pack_dir: str | Path,
    course_id: int,
    subject_slug: str | None = None,
    expect_course_slug: str | None = None,
    dry_run: bool = False,
) -> dict[str, int]:
    """Validate and seed one external subject pack into one explicit course."""
    resolved_pack = _external_pack_dir(pack_dir)
    resolved_subject = subject_slug or resolved_pack.name
    discovered = _scan_pack(resolved_pack, resolved_subject)
    validation = _validate_pack(discovered)
    _LOG.info(
        "pack_validation_ok problems=%s gates_run=%s gates_skipped=%s",
        validation["problems"],
        validation["gates_run"],
        validation["gates_skipped"],
    )

    engine_options = (
        {"execution_options": {"schema_translate_map": {"app": None, "internal": None}}}
        if database_url.startswith("sqlite")
        else {}
    )
    engine = create_async_engine(database_url, **engine_options)
    Session = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    stats = {
        "subjects": 1,
        "concepts": len(discovered),
        "problems": sum(len(problems) for *_, problems in discovered),
    }
    try:
        async with Session() as session:
            course = (
                await session.execute(select(Course).where(Course.id == course_id))
            ).scalar_one_or_none()
            if course is None:
                raise SeedInputError(
                    f"course id {course_id} does not exist; this seeder never creates a course"
                )
            if expect_course_slug is not None and course.slug != expect_course_slug:
                raise SeedInputError(
                    f"course id {course_id} has slug {course.slug!r}, "
                    f"expected {expect_course_slug!r}; wrote nothing"
                )
            check_course_pin(
                subject_slug=resolved_subject,
                course_id=course_id,
                course_slug=cast("str | None", course.slug),
            )
            _LOG.info(
                "seed_target course_id=%s course_name=%r course_slug=%s",
                course.id,
                course.name,
                course.slug,
            )
            _LOG.info(
                "seed_plan pack_dir=%s subject_slug=%s concepts=%s problems=%s dry_run=%s",
                resolved_pack,
                resolved_subject,
                len(discovered),
                validation["problems"],
                dry_run,
            )
            if dry_run:
                await session.rollback()
                _LOG.info("seed_dry_run", extra={"stats": stats})
                return stats
            for found_subject, concept_slug, payloads, problems in discovered:
                concept_id = await _upsert_concept(
                    session,
                    course_id=course_id,
                    subject_slug=found_subject,
                    slug=concept_slug,
                    payloads=payloads,
                )
                for problem in problems:
                    await _upsert_problem(
                        session,
                        concept_id=concept_id,
                        course_id=course_id,
                        problem_code=problem["code"],
                        difficulty=problem["difficulty"],
                        payload=problem["payload"],
                    )
            await session.commit()
            _LOG.info("seed_committed", extra={"stats": stats})
    finally:
        await engine.dispose()
    return stats


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--database-url", default=None, help="async PostgreSQL URL (defaults to env DATABASE_URL)"
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="walk + parse but rollback transaction"
    )
    parser.add_argument(
        "--pack-dir", default=None, help="external subject folder containing concepts/"
    )
    parser.add_argument(
        "--course-id",
        type=int,
        default=None,
        help="existing target course id; required with --pack-dir and for a "
        "course-pinned subject, otherwise needs --subject-slug",
    )
    parser.add_argument(
        "--subject-slug",
        default=None,
        help="with --pack-dir, the slug to store (default: its folder name); "
        "without it, seed only this in-repo subject",
    )
    parser.add_argument(
        "--expect-course-slug", default=None, help="abort unless --course-id has this slug"
    )
    parser.add_argument("--verbose", "-v", action="store_true")
    args = parser.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )

    import os

    db_url = args.database_url or os.environ.get("DATABASE_URL")
    if not db_url:
        print("ERROR: pass --database-url or set DATABASE_URL", file=sys.stderr)
        return 2

    if args.pack_dir is not None and args.course_id is None:
        print("ERROR: --pack-dir requires --course-id", file=sys.stderr)
        return 2
    if args.pack_dir is None and args.expect_course_slug is not None:
        print("ERROR: --expect-course-slug requires --pack-dir", file=sys.stderr)
        return 2
    try:
        if args.pack_dir is None:
            stats = asyncio.run(
                seed(
                    db_url,
                    dry_run=args.dry_run,
                    subject_slug=args.subject_slug,
                    course_id=args.course_id,
                )
            )
        else:
            stats = asyncio.run(
                seed_external_pack(
                    db_url,
                    pack_dir=args.pack_dir,
                    course_id=args.course_id,
                    subject_slug=args.subject_slug,
                    expect_course_slug=args.expect_course_slug,
                    dry_run=args.dry_run,
                )
            )
    except SeedInputError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"seeded: {stats}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
