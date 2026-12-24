"""The stage models on SQLite, the fast harness later Apollo tests run on."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import Table, select, text, update
from sqlalchemy.dialects import sqlite
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.persistence.stage_models import (
    ProblemAuthoringJob,
    ProblemStepScript,
    StageAttempt,
)
from database.models import Base

_MODELS: tuple[type[Any], ...] = (StageAttempt, ProblemStepScript, ProblemAuthoringJob)
_USER = "a0000000-0000-4000-8000-000000000001"


@pytest_asyncio.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(
            lambda sc: Base.metadata.create_all(
                sc, tables=[cast(Table, model.__table__) for model in _MODELS]
            )
        )
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


def _rows(**overrides: Any) -> tuple[StageAttempt, ProblemStepScript, ProblemAuthoringJob]:
    return (
        StageAttempt(
            attempt_id=1,
            course_id=1,
            user_id=_USER,
            problem_id=1,
            stage=1,
            started_stage=1,
            report=None,
            **overrides,
        ),
        ProblemStepScript(
            problem_id=1,
            course_id=1,
            status="usable",
            script_sha="sha",
            solution_fingerprint="fp",
            **overrides,
        ),
        ProblemAuthoringJob(
            course_id=1, concept_id=1, difficulty="intro", kind="problem", **overrides
        ),
    )


def test_integer_primary_keys_are_sqlite_integers() -> None:
    """As on the house models: only ``INTEGER PRIMARY KEY`` numbers its own rows."""
    for model in _MODELS:
        (key,) = model.__table__.primary_key.columns
        assert key.type.compile(dialect=sqlite.dialect()) == "INTEGER"


async def test_new_rows_carry_their_defaults_without_a_reload(db: AsyncSession) -> None:
    """A default only the database knows would need a lazy load, which async cannot do."""
    attempt, script, job = _rows()
    db.add_all([attempt, script, job])
    await db.commit()
    filled: list[object] = [attempt.practice_state, attempt.practice_rev, script.script]
    assert filled == [{}, 0, {}]
    queued: list[object] = [job.id, job.state, job.slot, job.attempt_count]
    assert queued == [1, "queued", 0, 0]
    spent: list[object] = [job.llm_calls, job.llm_tokens_in, job.llm_tokens_out, job.llm_cost_usd]
    assert spent == [0, 0, 0, 0]
    for row in (attempt, script, job):
        assert cast(datetime, row.created_at).utcoffset() == timedelta(0)
    assert await db.scalar(text("SELECT report IS NULL FROM stage_attempts"))


@pytest.mark.parametrize(
    ("model", "change"),
    [
        (StageAttempt, {"practice_rev": 1}),
        (ProblemStepScript, {"status": "unusable"}),
        (ProblemAuthoringJob, {"state": "completed"}),
    ],
)
async def test_every_update_moves_updated_at(
    db: AsyncSession, model: type[Any], change: dict[str, Any]
) -> None:
    db.add_all(_rows(updated_at=datetime(2000, 1, 1, tzinfo=UTC)))
    await db.commit()
    await db.execute(update(model).values(change))
    updated_at = await db.scalar(select(model.updated_at))
    assert updated_at is not None and updated_at.year > 2000


_JOB: dict[str, Any] = {
    "course_id": 1,
    "concept_id": 1,
    "difficulty": "intro",
    "kind": "problem",
    "problem_id": 1,
    "slot": 0,
}


async def _enqueue(db: AsyncSession, values: dict[str, Any]) -> bool:
    statement = insert(ProblemAuthoringJob).values(**values).on_conflict_do_nothing()
    return bool((await db.execute(statement.returning(ProblemAuthoringJob.id))).all())


@pytest.mark.parametrize(
    "difference",
    [
        {"course_id": 2},
        {"concept_id": 2},
        {"difficulty": "hard"},
        {"kind": "step_script"},
        {"problem_id": 2},
        {"slot": 1},
    ],
)
async def test_jobs_that_differ_in_one_key_column_are_both_queued(
    db: AsyncSession, difference: dict[str, Any]
) -> None:
    assert await _enqueue(db, _JOB)
    assert await _enqueue(db, {**_JOB, **difference})


@pytest.mark.parametrize("problem_id", [1, None])
async def test_one_job_holds_its_slot_until_it_finishes(
    db: AsyncSession, problem_id: int | None
) -> None:
    job = {**_JOB, "problem_id": problem_id}
    assert await _enqueue(db, job)
    for state in ("queued", "processing"):
        await db.execute(update(ProblemAuthoringJob).values(state=state))
        assert not await _enqueue(db, job)
    await db.execute(update(ProblemAuthoringJob).values(state="failed"))
    assert await _enqueue(db, job)
