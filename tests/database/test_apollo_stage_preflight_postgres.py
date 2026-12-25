"""Preflight on Postgres: a course whose Walkthrough would be empty is not ready."""

from __future__ import annotations

import argparse
import re
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.stage_models import ProblemAuthoringJob
from apollo.stages.authoring import spend
from apollo.stages.tests import factories
from config.settings import APOLLO_STAGES_ENV_NAMES
from database.models import Course
from scripts.apollo_stage_problems import _preflight

pytestmark = pytest.mark.integration


@pytest_asyncio.fixture
async def course_id(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> int:
    """A course with every switch preflight needs, and no problem yet."""
    course = Course(name="preflight", slug="preflight-scripts", subject_name="Test")
    db_session.add(course)
    await db_session.flush()
    tables_ready, courses, authoring = APOLLO_STAGES_ENV_NAMES[:3]
    monkeypatch.setenv(tables_ready, "1")
    monkeypatch.setenv(courses, str(course.id))
    monkeypatch.setenv(authoring, str(course.id))
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", str(spend.worst_case_job()[0]))
    return int(course.id)


async def _said(
    db: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> tuple[int, list[str]]:
    status = await _preflight(db, argparse.Namespace(course_id=course_id))
    return status, capsys.readouterr().out.splitlines()


def _about(lines: list[str], name: str) -> list[str]:
    return [line for line in lines if line.split(" ", 1)[1].startswith(f"{name}:")]


async def _concept(db: AsyncSession, course_id: int, name: str) -> Any:
    concept: Any = await factories.make_concept(db, course_id)
    concept.display_name = name
    await db.flush()
    return concept


async def test_a_course_with_no_step_script_at_all_fails(
    db_session: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    concept = await _concept(db_session, course_id, "Streamlines")
    await factories.make_problem(db_session, concept)

    status, lines = await _said(db_session, course_id, capsys)

    assert status == 1
    warned, failed = _about(lines, "step_scripts")
    assert warned.startswith(f"warn step_scripts: concept {concept.id} (Streamlines) intro:")
    assert "python -m scripts.apollo_write_step_scripts write" in warned
    assert failed.startswith("fail step_scripts:")


async def test_a_listed_course_with_no_problem_at_all_fails(
    db_session: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    status, lines = await _said(db_session, course_id, capsys)

    assert status == 1
    (failed,) = _about(lines, "step_scripts")
    assert failed.startswith("fail step_scripts:")


async def test_an_unscripted_concept_beside_a_scripted_one_is_a_warning_only(
    db_session: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    ready = await _concept(db_session, course_id, "Ready")
    empty = await _concept(db_session, course_id, "Empty")
    scripted = await factories.make_problem(db_session, ready)
    await factories.make_usable_script(db_session, scripted)
    # Scripted at one difficulty says nothing about another of the same concept.
    await factories.make_problem(db_session, ready, "p02", "hard")
    stale = await factories.make_problem(db_session, empty, "p03")
    await factories.make_usable_script(db_session, stale, stale=True)

    status, lines = await _said(db_session, course_id, capsys)

    assert status == 0
    assert [line.split(": teachable")[0] for line in _about(lines, "step_scripts")] == [
        f"warn step_scripts: concept {ready.id} (Ready) hard",
        f"warn step_scripts: concept {empty.id} (Empty) intro",
    ]


async def test_preflight_points_at_the_answer_keys(
    db_session: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    _, lines = await _said(db_session, course_id, capsys)

    (keys,) = _about(lines, "answer_keys")
    assert keys.startswith("info ") and "apollo_stage_problems documents" in keys


async def test_a_script_waiting_on_a_course_material_value_is_named(
    db_session: AsyncSession, course_id: int, capsys: pytest.CaptureFixture[str]
) -> None:
    concept = await _concept(db_session, course_id, "Tables")
    problem = await factories.make_problem(db_session, concept)
    row: Any = await factories.make_usable_script(db_session, problem)
    row.script = {
        "steps": [
            {"inputs": [{"symbol": "rho", "verified": False, "source": {"kind": "material"}}]}
        ]
    }
    await db_session.flush()

    status, lines = await _said(db_session, course_id, capsys)

    assert status == 1
    (warned,) = _about(lines, "material_inputs")
    assert warned.startswith(f"warn material_inputs: problem {problem.id} ")
    assert "step 1 rho" in warned and "confirm-material" in warned


async def test_a_course_with_no_authoring_is_told_so_and_still_passes(
    db_session: AsyncSession,
    course_id: int,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    concept = await _concept(db_session, course_id, "Hand written")
    problem = await factories.make_problem(db_session, concept)
    await factories.make_usable_script(db_session, problem)
    monkeypatch.delenv(APOLLO_STAGES_ENV_NAMES[2])

    status, lines = await _said(db_session, course_id, capsys)

    (authoring,) = _about(lines, "authoring_listed")
    assert authoring.startswith("info ") and "no new problems are written" in authoring
    assert status == 0


async def _job(db: AsyncSession, course_id: int, values: dict[str, Any]) -> None:
    """A queued job; a ``timedelta`` value is that long before now."""
    now = datetime.now(UTC)
    values = {
        key: now - value if isinstance(value, timedelta) else value for key, value in values.items()
    }
    concept = await _concept(db, course_id, "Queue")
    db.add(
        ProblemAuthoringJob(
            course_id=course_id,
            concept_id=concept.id,
            difficulty="intro",
            kind="problem",
            **values,
        )
    )
    await db.flush()


@pytest.mark.parametrize(
    "values, minutes",
    [
        ({"created_at": timedelta(days=3)}, 3 * 24 * 60),
        ({"created_at": timedelta(days=3), "next_attempt_at": timedelta(hours=2)}, 120),
        ({"state": "processing", "lease_expires_at": timedelta(hours=2)}, 120),
    ],
)
async def test_an_old_job_nobody_is_working_is_a_warning_with_its_age(
    db_session: AsyncSession,
    course_id: int,
    capsys: pytest.CaptureFixture[str],
    values: dict[str, Any],
    minutes: int,
) -> None:
    await _job(db_session, course_id, values)

    _, lines = await _said(db_session, course_id, capsys)

    (jobs,) = _about(lines, "jobs")
    assert jobs.startswith("warn jobs: open=1 ")
    said = re.search(r"waited (\d+) minutes", jobs)
    assert said and minutes <= int(said[1]) <= minutes + 5


@pytest.mark.parametrize(
    "values",
    [
        {"created_at": timedelta(minutes=50)},
        {"created_at": timedelta(days=1), "next_attempt_at": timedelta(minutes=-60)},
        {"created_at": timedelta(days=1), "next_attempt_at": timedelta(minutes=2)},
        {
            "created_at": timedelta(days=1),
            "state": "processing",
            "lease_expires_at": timedelta(minutes=-10),
        },
    ],
    ids=["new", "deferred", "just_due", "being_worked"],
)
async def test_a_job_that_is_not_overdue_is_no_warning(
    db_session: AsyncSession,
    course_id: int,
    capsys: pytest.CaptureFixture[str],
    values: dict[str, Any],
) -> None:
    await _job(db_session, course_id, values)

    _, lines = await _said(db_session, course_id, capsys)

    (jobs,) = _about(lines, "jobs")
    assert jobs.startswith("info jobs: open=1 ")
    assert "waited" not in jobs
