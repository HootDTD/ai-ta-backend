"""The step-script CLI: course guard, dry run, exit codes and what it prints."""

from __future__ import annotations

import asyncio
import logging
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages import script_store
from apollo.stages.script_schema import document_sha
from apollo.stages.scripts import solution_fingerprint
from database.models import Base
from scripts.apollo_write_step_scripts import main

_SCHEMA_MAP = {"schema_translate_map": {"app": None, "internal": None}}


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    """SQLite with course 1 holding one teachable problem and course 2 holding none."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"

    async def build() -> None:
        engine = create_async_engine(url, execution_options=_SCHEMA_MAP)
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "CREATE TABLE courses (id INTEGER PRIMARY KEY, name TEXT, slug TEXT)"
            )
            await conn.exec_driver_sql(
                "INSERT INTO courses VALUES (1, 'Fluids', 'fluids'), (2, 'Empty', 'empty')"
            )
            await conn.run_sync(
                lambda sc: Base.metadata.create_all(
                    sc, tables=[Problem.__table__, ProblemStepScript.__table__]
                )
            )
        async with AsyncSession(engine) as db:
            db.add(
                Problem(
                    id=11,
                    course_id=1,
                    concept_id=1,
                    problem_code="bern_01",
                    difficulty="intro",
                    problem_text="solve",
                    reference_solution={},
                    tier=2,
                )
            )
            await db.commit()
        await engine.dispose()

    asyncio.run(build())
    return url


def _rows(url: str) -> list[ProblemStepScript]:
    async def read() -> list[ProblemStepScript]:
        engine = create_async_engine(url, execution_options=_SCHEMA_MAP)
        async with AsyncSession(engine) as db:
            rows = list((await db.execute(select(ProblemStepScript))).scalars())
        await engine.dispose()
        return rows

    return asyncio.run(read())


@pytest.fixture
def no_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a model or embedding call was made")

    monkeypatch.setattr(script_store, "write_script", refuse)
    monkeypatch.setattr(script_store, "gather_excerpts", refuse)


def _args(url: str, command: str = "write", course: int = 1, slug: str = "fluids") -> list[str]:
    return [command, "--course-id", str(course), "--expect-slug", slug, "--database-url", url]


@pytest.mark.parametrize(
    ("course", "slug", "said"),
    [(1, "macro", "has slug 'fluids', expected 'macro'"), (9, "fluids", "does not exist")],
    ids=["slug mismatch", "unknown course"],
)
@pytest.mark.parametrize(
    "extra",
    [["write"], ["mark-unusable", "--problem-id", "11", "--reason", "x"]],
    ids=["write", "mark-unusable"],
)
def test_slug_mismatch_writes_nothing_and_exits_2(
    db_url: str,
    no_calls: None,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
    course: int,
    slug: str,
    said: str,
) -> None:
    command, *options = extra

    assert main(_args(db_url, command, course, slug) + options) == 2

    assert said in capsys.readouterr().out
    assert _rows(db_url) == []


def test_dry_run_makes_no_model_call(
    db_url: str, no_calls: None, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(_args(db_url) + ["--dry-run"]) == 0

    out = capsys.readouterr().out
    assert out.startswith("course 1: Fluids (fluids)\n")
    assert "problem 11 bern_01" in out and "1 problem would be written" in out
    assert _rows(db_url) == []


@pytest.mark.parametrize("dry_run", [["--dry-run"], []], ids=["dry run", "real run"])
def test_empty_selection_is_never_silent(
    db_url: str, no_calls: None, capsys: pytest.CaptureFixture[str], dry_run: list[str]
) -> None:
    assert main(_args(db_url, course=2, slug="empty") + dry_run) == 0

    assert "no problem to write; the course has 0 tier-2 problems" in capsys.readouterr().out


def test_database_url_is_never_printed(
    db_url: str,
    no_calls: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    monkeypatch.setenv("SUPABASE_DB_URL", db_url)
    assert main(["write", "--course-id", "1", "--expect-slug", "fluids", "--dry-run"]) == 0
    remote = "postgresql+asyncpg://owner:s3cretpw@127.0.0.1:1/postgres"
    with pytest.raises(OSError) as refused:
        main(_args(remote) + ["--dry-run"])

    captured = capsys.readouterr()
    seen = captured.out + captured.err + caplog.text + str(refused.value)
    assert "database host: 127.0.0.1" in caplog.text
    for secret in (db_url, "s3cretpw", "owner:"):
        assert secret not in seen


def test_missing_database_url_exits_2(
    no_calls: None, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)

    assert main(["write", "--course-id", "1", "--expect-slug", "fluids"]) == 2

    assert "SUPABASE_DB_URL" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("outcome", "status"), [("usable", 0), ("error", 1)], ids=["all written", "one error"]
)
def test_write_prints_each_problem_and_exits_1_on_an_error(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    outcome: str,
    status: int,
) -> None:
    asked: dict[str, Any] = {}

    async def write(factory: object, course_id: int, **options: Any) -> script_store.CourseReport:
        asked.update(options, course_id=course_id)
        line = script_store.ProblemReport(
            problem_id=11,
            code="bern_01",
            outcome=outcome,  # type: ignore[arg-type]
            reason="timeout: slow" if outcome == "error" else None,
            steps=3,
            residual_checked=2,
            residual_not_checkable=1,
            excerpts=4,
            calls=2,
            cost_usd=Decimal("0.008"),
        )
        return script_store.CourseReport((line,), stopped_by_budget=True)

    monkeypatch.setattr(script_store, "write_course_scripts", write)

    assert main(_args(db_url) + ["--problem-id", "11", "--force", "--max-usd", "1.5"]) == status

    assert asked == {"course_id": 1, "problem_id": 11, "force": True, "max_usd": Decimal("1.5")}
    out = capsys.readouterr().out
    assert (
        f"problem 11 bern_01: {outcome} steps=3 residual=2/1 excerpts=4 calls=2 cost_usd=0.008"
        in out
    )
    assert ("timeout: slow" in out) == (outcome == "error")
    assert "total cost_usd=0.008" in out and "stopped: the budget" in out


def test_mark_unusable_stores_the_reason_for_a_problem_of_the_course(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    mark = _args(db_url, "mark-unusable") + ["--reason", "wrong figure", "--problem-id"]

    assert main(mark + ["99"]) == 2
    assert _rows(db_url) == []
    assert main(mark + ["11"]) == 0

    (row,) = _rows(db_url)
    assert (row.problem_id, row.status, row.unusable_reason) == (11, "unusable", "wrong figure")
    out = capsys.readouterr().out
    assert "problem 99 is not in course 1" in out and "problem 11 marked unusable" in out


def _add_material_script(url: str) -> None:
    script = {
        "steps": [
            {
                "inputs": [
                    {
                        "symbol": "rho",
                        "value": "1000",
                        "unit": "kg/m^3",
                        "verified": False,
                        "source": {"kind": "material", "doc_id": 7, "note": "table 2, water"},
                    }
                ]
            }
        ]
    }

    async def add() -> None:
        engine = create_async_engine(url, execution_options=_SCHEMA_MAP)
        async with AsyncSession(engine) as db:
            problem = await db.get_one(Problem, 11)
            db.add(
                ProblemStepScript(
                    problem_id=11,
                    course_id=1,
                    status="usable",
                    script=script,
                    script_sha="sha-as-shown",
                    solution_fingerprint=solution_fingerprint(problem),
                )
            )
            await db.commit()
        await engine.dispose()

    asyncio.run(add())


def test_confirm_material_records_only_the_script_the_person_was_shown(
    db_url: str, no_calls: None, capsys: pytest.CaptureFixture[str]
) -> None:
    _add_material_script(db_url)
    command = _args(db_url, "confirm-material") + ["--problem-id", "11"]

    assert main(command) == 0

    shown = capsys.readouterr().out
    assert "step 1 rho = 1000 kg/m^3 (document 7: table 2, water)" in shown
    assert "--sha sha-as-shown" in shown
    assert main(command + ["--sha", "an-older-one"]) == 2
    assert "wrote nothing" in capsys.readouterr().out
    assert _rows(db_url)[0].script["steps"][0]["inputs"][0]["verified"] is False

    assert main(command + ["--sha", "sha-as-shown"]) == 0

    (row,) = _rows(db_url)
    assert row.script["steps"][0]["inputs"][0]["verified"] is True
    assert row.script_sha == document_sha(row.script)
    assert main(command) == 2
