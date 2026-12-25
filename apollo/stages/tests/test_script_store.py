"""Storing step scripts and writing a course's scripts (contracts 3.2, 6.1)."""

from __future__ import annotations

import copy
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import Table, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages import script_store
from apollo.stages.script_schema import StoredScript, document_sha, script_sha
from apollo.stages.script_store import (
    CourseReport,
    confirm_material,
    mark_unusable,
    problems_to_write,
    write_course_scripts,
)
from apollo.stages.script_writer import Excerpt
from apollo.stages.scripts import load_usable_script, solution_fingerprint
from apollo.stages.tests.test_script_writer import (
    _CALL_COST,
    _FIXTURE,
    _GOOD,
    _REPO,
    APITimeoutError,
    _bad_format,
    _bad_number,
    _Client,
    _reply,
)
from database.models import Base

_PAYLOAD = json.loads((_REPO / _FIXTURE["problem_file"]).read_text())
_Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _no_retrieval(monkeypatch: pytest.MonkeyPatch) -> None:
    async def nothing(db: AsyncSession, **kwargs: Any) -> tuple[()]:
        return ()

    monkeypatch.setattr(script_store, "gather_excerpts", nothing)


@pytest_asyncio.fixture
async def factory(tmp_path: Path) -> AsyncIterator[_Factory]:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{tmp_path / 'scripts.db'}",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        # The real courses table needs Postgres types.
        await conn.exec_driver_sql("CREATE TABLE courses (id INTEGER PRIMARY KEY, name TEXT)")
        await conn.exec_driver_sql("INSERT INTO courses (id, name) VALUES (1, 'Fluids')")
        await conn.run_sync(
            lambda sc: Base.metadata.create_all(
                sc,
                tables=[
                    cast(Table, Problem.__table__),
                    cast(Table, ProblemStepScript.__table__),
                ],
            )
        )
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


def _problem(number: int, **overrides: Any) -> Problem:
    row = Problem.from_pydantic_payload(_PAYLOAD, course_id=1, concept_id=1)
    fields = {"id": number, "problem_code": f"p{number:02d}", "tier": 2, **overrides}
    for name, value in fields.items():
        setattr(row, name, value)
    return row


async def _add(factory: _Factory, *rows: Any) -> None:
    async with factory() as db:
        db.add_all(rows)
        await db.commit()


# Any: the legacy Column typing makes strict mypy reject comparing a row's fields.
async def _scripts(factory: _Factory) -> dict[int, Any]:
    async with factory() as db:
        rows = (await db.execute(select(ProblemStepScript))).scalars()
        return {cast(int, row.problem_id): row for row in rows}


def _stored_row(problem: Problem, status: str = "usable", **overrides: Any) -> ProblemStepScript:
    fields = {
        "problem_id": problem.id,
        "course_id": 1,
        "status": status,
        "script": {"kept": True},
        "script_sha": "old-sha",
        "solution_fingerprint": solution_fingerprint(problem),
    }
    return ProblemStepScript(**{**fields, **overrides})


async def _write(
    factory: _Factory, client: _Client, *, max_usd: str = "5", force: bool = False
) -> CourseReport:
    return await write_course_scripts(
        factory, 1, force=force, max_usd=Decimal(max_usd), client=client
    )


async def test_unusable_result_is_stored_with_its_reason_and_not_loaded(
    factory: _Factory,
) -> None:
    await _add(factory, _problem(1))

    report = await _write(factory, _Client(_reply(_bad_number())))

    (line,) = report.problems
    assert (line.problem_id, line.code, line.outcome, line.steps) == (1, "p01", "unusable", 0)
    assert (line.calls, line.cost_usd, line.excerpts) == (1, _CALL_COST, 0)
    assert line.reason is not None and "disagrees" in line.reason
    row = (await _scripts(factory))[1]
    assert (row.status, row.unusable_reason) == ("unusable", line.reason)
    assert row.script == {"draft": _bad_number()}
    assert row.script_sha == document_sha({"draft": _bad_number()})
    assert (row.model, row.reasoning_effort) == ("gpt-6.2-sol", "high")
    async with factory() as db:
        assert await load_usable_script(db, _problem(1)) is None

    good = await _write(factory, _Client(_reply(_GOOD)), force=True)

    (line,) = good.problems
    assert (line.outcome, line.reason, line.steps) == ("usable", None, 3)
    assert line.residual_checked + line.residual_not_checkable > 0
    row = (await _scripts(factory))[1]
    assert (row.status, row.unusable_reason) == ("usable", None)
    assert row.script_sha == script_sha(StoredScript.model_validate(row.script))


async def test_mark_unusable_keeps_the_script_and_checks_the_course(factory: _Factory) -> None:
    scripted, bare = _problem(1), _problem(2)
    await _add(factory, scripted, bare, _stored_row(scripted))

    async with factory() as db:
        assert not await mark_unusable(db, problem_id=1, course_id=2, reason="wrong")
        assert not await mark_unusable(db, problem_id=9, course_id=1, reason="wrong")
        assert await mark_unusable(db, problem_id=1, course_id=1, reason="bad hint")
        assert await mark_unusable(db, problem_id=2, course_id=1, reason="no figure")
        await db.commit()

    rows = await _scripts(factory)
    assert set(rows) == {1, 2}
    kept = rows[1]
    assert (kept.status, kept.unusable_reason) == ("unusable", "bad hint")
    assert (kept.script, kept.script_sha) == ({"kept": True}, "old-sha")
    new = rows[2]
    assert (new.status, new.unusable_reason, new.script) == ("unusable", "no figure", {})
    assert (new.course_id, new.script_sha) == (1, document_sha({}))
    assert new.solution_fingerprint == solution_fingerprint(bare)


async def test_current_scripts_are_skipped_unless_forced(factory: _Factory) -> None:
    usable, unusable, stale, missing = (_problem(i) for i in (1, 2, 3, 4))
    await _add(
        factory,
        usable,
        unusable,
        stale,
        missing,
        _stored_row(usable),
        _stored_row(unusable, "unusable"),
        _stored_row(stale, solution_fingerprint="before an edit"),
    )

    async with factory() as db:
        assert [p.id for p in await problems_to_write(db, 1)] == [3, 4]
        assert [p.id for p in await problems_to_write(db, 1, force=True)] == [1, 2, 3, 4]
        assert [p.id for p in await problems_to_write(db, 1, problem_id=4)] == [4]
        assert await problems_to_write(db, 1, problem_id=1) == []


async def test_forced_rewrite_that_fails_keeps_the_usable_script(factory: _Factory) -> None:
    current, stale = _problem(1), _problem(2)
    await _add(
        factory,
        current,
        stale,
        _stored_row(current),
        _stored_row(stale, solution_fingerprint="before an edit"),
    )

    report = await _write(
        factory, _Client(_reply(_bad_number()), _reply(_bad_number())), force=True
    )

    assert [line.outcome for line in report.problems] == ["kept_previous", "unusable"]
    assert report.problems[0].reason is not None
    assert report.total_cost_usd == 2 * _CALL_COST
    rows = await _scripts(factory)
    assert (rows[1].status, rows[1].script, rows[1].script_sha) == (
        "usable",
        {"kept": True},
        "old-sha",
    )
    assert rows[2].status == "unusable"


async def test_generated_quarantined_and_tier1_problems_are_not_written(
    factory: _Factory,
) -> None:
    await _add(
        factory,
        _problem(1, provenance={}, solution_source=None),
        _problem(2, solution_source="generated"),
        _problem(3, provenance={"source": "generated"}),
        _problem(4, quarantined_at=datetime.now(UTC)),
        _problem(5, tier=1),
        _problem(6, course_id=2),
        _problem(7, provenance={"source": "teacher"}),
    )

    async with factory() as db:
        assert [p.id for p in await problems_to_write(db, 1, force=True)] == [1, 2, 7]
        # Only the teachable count, for the CLI's empty-selection line.
        assert await script_store.count_teachable_problems(db, 1) == 5


async def test_one_outage_does_not_stop_the_run(factory: _Factory) -> None:
    await _add(factory, _problem(1), _problem(2))

    report = await _write(factory, _Client(APITimeoutError(), _reply(_GOOD)))

    assert [line.outcome for line in report.problems] == ["error", "usable"]
    failed = report.problems[0]
    assert (failed.calls, failed.cost_usd) == (0, Decimal(0))
    assert failed.reason is not None and failed.reason.startswith("timeout")
    assert not report.stopped_by_budget
    assert set(await _scripts(factory)) == {2}


async def test_outage_after_a_paid_call_counts_toward_the_budget(factory: _Factory) -> None:
    await _add(factory, _problem(1), _problem(2))

    report = await _write(
        factory, _Client(_reply(_bad_format()), APITimeoutError()), max_usd=str(_CALL_COST)
    )

    (line,) = report.problems
    assert (line.outcome, line.calls, line.cost_usd) == ("error", 1, _CALL_COST)
    assert report.total_cost_usd == _CALL_COST and report.stopped_by_budget
    assert await _scripts(factory) == {}


async def test_budget_stops_before_the_next_problem(factory: _Factory) -> None:
    await _add(factory, _problem(1), _problem(2), _problem(3))

    report = await _write(factory, _Client(_reply(_GOOD)), max_usd=str(_CALL_COST))

    assert [line.problem_id for line in report.problems] == [1]
    assert report.stopped_by_budget
    assert set(await _scripts(factory)) == {1}


async def test_no_session_is_open_during_the_model_call(factory: _Factory) -> None:
    await _add(factory, _problem(1), _problem(2))
    open_sessions = 0

    @asynccontextmanager
    async def counted() -> AsyncIterator[AsyncSession]:
        nonlocal open_sessions
        async with factory() as db:
            open_sessions += 1
            try:
                yield db
            finally:
                open_sessions -= 1

    class Watched(_Client):
        def __init__(self) -> None:
            super().__init__(_reply(_GOOD), _reply(_GOOD))
            self.seen: list[int] = []

        def _create(self, **kwargs: Any) -> Any:
            self.seen.append(open_sessions)
            return super()._create(**kwargs)

    client = Watched()
    report = await write_course_scripts(
        cast(_Factory, counted), 1, max_usd=Decimal(5), client=client
    )

    assert client.seen == [0, 0]
    assert [line.outcome for line in report.problems] == ["usable", "usable"]
    assert client.payload(0)["course"] == "Fluids"


def _material_draft() -> dict[str, Any]:
    """The packaged script with its density read from course material."""
    draft = copy.deepcopy(_GOOD)
    density = next(
        item for step in draft["steps"] for item in step["inputs"] if item["symbol"] == "rho"
    )
    density["source"].update(kind="material", doc_id=7, note="table 2, water")
    density["value"] = "1000"
    return draft


async def test_a_written_script_that_waits_on_a_person_says_so(
    factory: _Factory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The operator must learn that a script reported usable is not offered yet."""

    async def excerpts(db: AsyncSession, **kwargs: Any) -> tuple[Excerpt, ...]:
        return (Excerpt(7, "Table 2", "water: 1000 kg/m^3"),)

    monkeypatch.setattr(script_store, "gather_excerpts", excerpts)
    await _add(factory, _problem(1))

    report = await _write(factory, _Client(_reply(_material_draft())))

    (line,) = report.problems
    assert line.outcome == "usable"
    assert line.reason == "not offered until confirm-material: step 3 rho"


@pytest.mark.parametrize(
    "row",
    [{"status": "unusable"}, {"solution_fingerprint": "before an edit"}],
    ids=["unusable", "stale"],
)
async def test_nothing_is_confirmed_on_a_script_that_would_not_be_offered(
    factory: _Factory, row: dict[str, Any]
) -> None:
    problem = _problem(1)
    script = {"steps": [{"inputs": [{"symbol": "rho", "source": {"kind": "material"}}]}]}
    await _add(factory, problem, _stored_row(problem, script=script, **row))

    async with factory() as db:
        assert await confirm_material(db, problem_id=1, course_id=1, sha="old-sha") == ("", [])
