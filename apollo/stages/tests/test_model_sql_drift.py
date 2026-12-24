"""Drift guard: every CHECK enum in the stages migration has an equal Python tuple.

The ORM declares no CHECK constraints, so nothing else stops code from writing a
value the database rejects.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from apollo.stages import model

_MIGRATION = (
    Path(__file__).resolve().parents[3]
    / "supabase"
    / "migrations"
    / "20261223120000_apollo_stages.sql"
)


def _check_values(constraint: str) -> set[str]:
    """Values of the first ``IN (...)`` list inside the named CHECK."""
    sql = _MIGRATION.read_text(encoding="utf-8")
    match = re.search(rf"CONSTRAINT\s+{constraint}\s+CHECK\s*\([^,;]*?\sIN\s*\(([^)]*)\)", sql)
    assert match, f"no `IN (...)` list in CHECK {constraint}"
    return {value.strip().strip("'") for value in match.group(1).split(",")}


@pytest.mark.parametrize(
    ("constraint", "allowed"),
    [
        ("stage_attempts__stage__check", model.ROW_STAGES),
        ("stage_attempts__started_stage__check", model.ROW_STAGES),
        ("stage_attempts__opened_at__check", model.PRACTICE_STAGES),
        ("stage_attempts__turn_claimed_at__check", model.PRACTICE_STAGES),
        ("stage_attempts__completion__check", model.PRACTICE_STAGES),
        ("problem_step_scripts__status__check", model.SCRIPT_STATUSES),
        ("problem_authoring_jobs__difficulty__check", model.DIFFICULTIES),
        ("problem_authoring_jobs__kind__check", model.JOB_KINDS),
        ("problem_authoring_jobs__state__check", model.JOB_STATES),
    ],
)
def test_python_tuple_matches_sql_check(constraint: str, allowed: tuple[int | str, ...]) -> None:
    assert _check_values(constraint) == {str(value) for value in allowed}


def test_job_difficulties_are_the_problem_schema_difficulties() -> None:
    from typing import get_args

    from apollo.schemas.problem import Difficulty

    assert model.DIFFICULTIES == get_args(Difficulty)
