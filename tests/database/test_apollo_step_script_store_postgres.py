"""The step-script store on real JSONB (the columns the SQLite tests only imitate)."""

from __future__ import annotations

import asyncio
import json
import uuid
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import func, select, update

from apollo.persistence.models import Concept, Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages import script_store
from apollo.stages.script_schema import StoredScript, document_sha, script_sha
from apollo.stages.script_store import problems_to_write, save_script, write_course_scripts
from apollo.stages.script_writer import WrittenScript, write_script
from apollo.stages.scripts import load_usable_script, solution_fingerprint
from apollo.stages.tests.test_script_writer import (
    _FACTS,
    _FIXTURE,
    _GOOD,
    _REPO,
    _Client,
    _reply,
)
from database.models import Course

pytestmark = pytest.mark.integration

_PAYLOAD = json.loads((_REPO / _FIXTURE["problem_file"]).read_text())


async def _seed(db, slug: str | None = None, **columns: Any) -> Problem:
    tag = slug or uuid.uuid4().hex[:10]
    course = Course(name=tag, slug=tag, subject_name="Physics")
    db.add(course)
    await db.flush()
    concept = Concept(
        course_id=course.id,
        subject_slug="physics",
        subject_display_name="Physics",
        slug=tag,
        display_name=tag,
    )
    db.add(concept)
    await db.flush()
    problem = Problem.from_pydantic_payload(
        _PAYLOAD, course_id=course.id, concept_id=concept.id, tier=2, **columns
    )
    db.add(problem)
    await db.flush()
    return problem


def _usable() -> WrittenScript:
    written = write_script(_FACTS, (), client=_Client(_reply(_GOOD)))
    assert written.stored is not None
    return written


async def _save(db, problem: Problem, written: WrittenScript) -> None:
    await save_script(
        db,
        problem_id=problem.id,
        course_id=problem.course_id,
        fingerprint=solution_fingerprint(problem),
        written=written,
    )
    await db.commit()


async def test_saved_script_round_trips_and_loads_as_usable(db_session):
    problem = await _seed(db_session)
    written = _usable()
    await _save(db_session, problem, written)
    db_session.expunge_all()

    row = await load_usable_script(db_session, problem)

    assert row is not None
    stored = StoredScript.model_validate(row.script)
    assert stored == written.stored
    assert script_sha(stored) == row.script_sha


async def test_save_twice_updates_one_row(db_session):
    problem = await _seed(db_session)
    await _save(db_session, problem, _usable())
    second = WrittenScript("unusable", "refusal", None, None, (), "gpt-6.2-sol", "high")
    await _save(db_session, problem, second)
    db_session.expunge_all()

    where = ProblemStepScript.problem_id == problem.id
    count = select(func.count()).select_from(ProblemStepScript).where(where)
    assert await db_session.scalar(count) == 1
    row = (await db_session.execute(select(ProblemStepScript).where(where))).scalar_one()
    assert (row.status, row.unusable_reason, row.script) == ("unusable", "refusal", {"draft": None})
    assert row.script_sha == document_sha({"draft": None})


async def test_problem_edited_during_the_call_leaves_a_stale_script(
    pg_committing_sessions, monkeypatch
):
    factory, slug_prefix = pg_committing_sessions
    async with factory() as db:
        problem = await _seed(db, f"{slug_prefix}-edit")
        await db.commit()

    async def nothing(db, **kwargs):
        return ()

    monkeypatch.setattr(script_store, "gather_excerpts", nothing)
    loop = asyncio.get_running_loop()

    async def edit() -> None:
        async with factory() as db:
            await db.execute(
                update(Problem).where(Problem.id == problem.id).values(target_unknown="other")
            )
            await db.commit()

    class Editing(_Client):
        def _create(self, **kwargs):
            asyncio.run_coroutine_threadsafe(edit(), loop).result(timeout=10)
            return super()._create(**kwargs)

    report = await write_course_scripts(
        factory, problem.course_id, max_usd=Decimal(5), client=Editing(_reply(_GOOD))
    )

    assert [line.outcome for line in report.problems] == ["usable"]
    async with factory() as db:
        edited = await db.get(Problem, problem.id)
        assert edited is not None and edited.target_unknown == "other"
        assert await load_usable_script(db, edited) is None
        assert [p.id for p in await problems_to_write(db, problem.course_id)] == [problem.id]


async def test_hand_written_problem_with_empty_provenance_is_selected(db_session):
    """A plain ``!=`` on an absent JSONB key is NULL and would select nothing."""
    problem = await _seed(db_session, provenance={}, solution_source=None)
    generated = Problem(
        course_id=problem.course_id,
        concept_id=problem.concept_id,
        problem_code="p02",
        difficulty="intro",
        problem_text="solve",
        reference_solution={},
        provenance={"source": "generated"},
    )
    db_session.add(generated)
    await db_session.flush()

    selected = await problems_to_write(db_session, problem.course_id)

    assert [row.id for row in selected] == [problem.id]
