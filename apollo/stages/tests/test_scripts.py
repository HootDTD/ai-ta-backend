"""Step-script staleness and the usable-script reads (contracts 3.5)."""

from __future__ import annotations

import copy
from collections.abc import AsyncIterator
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import Table, event
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages.script_eval import evaluate_script
from apollo.stages.script_schema import ScriptDraft
from apollo.stages.scripts import (
    load_usable_script,
    solution_fingerprint,
    usable_script_problem_ids,
)
from apollo.stages.tests.test_script_writer import _FACTS, _GOOD
from database.models import Base


def _problem(problem_id: int = 1, **overrides: Any) -> Problem:
    fields = {
        "id": problem_id,
        "given_values": {"a": 2.0},
        "target_unknown": "x",
        "reference_solution": {
            "version": 1,
            "steps": [
                {"step": 1, "entry_type": "equation", "id": "e1", "content": {"symbolic": "x - a"}}
            ],
        },
    }
    return Problem(**{**fields, **overrides})


def test_fingerprint_golden_vector() -> None:
    """A changed canonical form would silently mark every stored script stale."""
    # sha256 of {"given_values":{"a":2.0},"steps":[{"content":{"symbolic":"x - a"},
    # "entry_type":"equation","id":"e1","step":1}],"target_unknown":"x"} (one line)
    assert (
        solution_fingerprint(_problem())
        == "7ea375910b812fd59113af6ae2d8cc79c489bc13b3e28cbdb3e9b9972dd06136"
    )


@pytest.mark.parametrize(
    "annotation",
    [{"entity_key": "eq.x"}, {"entity_key": None}, {"declared_paths": [["e1"]]}],
)
def test_fingerprint_ignores_graph_annotations(annotation: dict[str, Any]) -> None:
    """Annotating a problem for grading must not make its script stale."""
    annotated = _problem()
    annotated.reference_solution = copy.deepcopy(annotated.reference_solution)
    annotated.reference_solution["steps"][0].update(annotation)
    assert solution_fingerprint(annotated) == solution_fingerprint(_problem())


def test_fingerprint_does_not_modify_the_problem() -> None:
    problem = _problem()
    problem.reference_solution["steps"][0]["entity_key"] = "eq.x"
    solution_fingerprint(problem)
    assert problem.reference_solution["steps"][0]["entity_key"] == "eq.x"


@pytest.mark.parametrize(
    "missing",
    [
        {"reference_solution": None},
        {"reference_solution": {"steps": None}},
        {"given_values": None},
        {"target_unknown": None},
    ],
    ids=["solution", "steps", "given values", "target"],
)
def test_fingerprint_reads_a_missing_part_as_empty(missing: dict[str, Any]) -> None:
    """A JSON null in the problem row must not break the reads or change the hash."""
    empty: dict[str, Any] = {
        "reference_solution": {"steps": []},
        "given_values": {},
        "target_unknown": "",
    }
    part = next(iter(missing))
    assert solution_fingerprint(_problem(**missing)) == solution_fingerprint(
        _problem(**{part: empty[part]})
    )


def _edited_step_content() -> Problem:
    problem = _problem()
    problem.reference_solution["steps"][0]["content"]["symbolic"] = "x + a"
    return problem


@pytest.mark.parametrize(
    "changed",
    [
        _edited_step_content(),
        _problem(given_values={"a": 3.0}),
        _problem(target_unknown="y"),
    ],
    ids=["step content", "given value", "target"],
)
def test_fingerprint_changes_with_the_solution(changed: Problem) -> None:
    assert solution_fingerprint(changed) != solution_fingerprint(_problem())


@pytest_asyncio.fixture
async def script_db() -> AsyncIterator[tuple[AsyncSession, list[str]]]:
    """SQLite with only the script table, plus the SQL statements it received."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sc: Base.metadata.create_all(
                sc, tables=[cast(Table, ProblemStepScript.__table__)]
            )
        )
    statements: list[str] = []
    event.listen(
        engine.sync_engine,
        "before_cursor_execute",
        lambda conn, cursor, statement, *rest: statements.append(statement),
    )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session, statements
    await engine.dispose()


def _script(problem: Problem, **overrides: Any) -> ProblemStepScript:
    fields = {
        "problem_id": problem.id,
        "course_id": 1,
        "status": "usable",
        "script": {"version": 1},
        "script_sha": "sha",
        "solution_fingerprint": solution_fingerprint(problem),
    }
    return ProblemStepScript(**{**fields, **overrides})


async def _seed(db: AsyncSession) -> list[Problem]:
    """Problems 1 usable, 2 marked unusable, 3 stale, 4 without a script."""
    problems = [_problem(i) for i in (1, 2, 3, 4)]
    db.add_all(
        [
            _script(problems[0]),
            _script(problems[1], status="unusable", unusable_reason="no steps"),
            _script(problems[2], solution_fingerprint="old"),
        ]
    )
    await db.commit()
    return problems


async def test_load_usable_script_excludes_unusable_stale_and_missing(
    script_db: tuple[AsyncSession, list[str]],
) -> None:
    db, _ = script_db
    usable, unusable, stale, missing = await _seed(db)
    row = await load_usable_script(db, usable)
    assert row is not None
    loaded: tuple[object, object] = (row.problem_id, row.script)
    assert loaded == (1, {"version": 1})
    for problem in (unusable, stale, missing):
        assert await load_usable_script(db, problem) is None


async def test_usable_script_problem_ids_uses_exactly_one_query(
    script_db: tuple[AsyncSession, list[str]],
) -> None:
    db, statements = script_db
    problems = await _seed(db)
    statements.clear()
    assert await usable_script_problem_ids(db, problems) == {1}
    assert len(statements) == 1


async def test_usable_script_problem_ids_ignores_problems_not_asked_about(
    script_db: tuple[AsyncSession, list[str]],
) -> None:
    db, _ = script_db
    problems = await _seed(db)
    assert await usable_script_problem_ids(db, problems[1:]) == set()
    assert await usable_script_problem_ids(db, []) == set()


def _material_script(*, confirmed: bool) -> dict[str, Any]:
    """The packaged Bernoulli script with one value marked as read from course material."""
    evaluation = evaluate_script(ScriptDraft.model_validate(_GOOD), _FACTS)
    assert evaluation.stored is not None
    script = evaluation.stored.model_dump(mode="json")
    script["steps"][0]["inputs"][0]["source"].update(kind="material", doc_id=7, note="table 2")
    script["steps"][0]["inputs"][0]["verified"] = confirmed
    return script


async def _offered(script: dict[str, Any]) -> tuple[bool, bool]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sc: Base.metadata.create_all(
                sc,
                tables=[
                    cast(Table, Problem.__table__),
                    cast(Table, ProblemStepScript.__table__),
                ],
            )
        )
    problem = _problem()
    async with AsyncSession(engine) as db:
        db.add(
            ProblemStepScript(
                problem_id=1,
                course_id=1,
                status="usable",
                script=script,
                script_sha="sha",
                solution_fingerprint=solution_fingerprint(problem),
            )
        )
        await db.commit()
        loaded = await load_usable_script(db, problem) is not None
        listed = await usable_script_problem_ids(db, [problem]) == {1}
    await engine.dispose()
    return loaded, listed


@pytest.mark.parametrize("confirmed", [False, True])
async def test_a_course_material_value_is_offered_only_once_a_person_confirmed_it(
    confirmed: bool,
) -> None:
    """Nobody and nothing has checked a value read from course material."""
    assert await _offered(_material_script(confirmed=confirmed)) == (confirmed, confirmed)
