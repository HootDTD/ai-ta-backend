"""Spec rule 18: the grade-on-reasoning switch has one reader and one caller.

A second reader would grade a course by the rule where the Done path says it is
off (or inert on the Jev judge) and records no marker.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.unit

_ENV = "APOLLO_REASONING_GRADING_COURSE_IDS"
_HELPER = "apollo_reasoning_grading_for_course"
_REPO_ROOT = Path(__file__).resolve().parents[1]


def _non_test_sources() -> dict[str, ast.Module]:
    listed = subprocess.run(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "*.py"],
        cwd=_REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    return {
        name: ast.parse((_REPO_ROOT / name).read_text(encoding="utf-8-sig"))
        for name in listed
        if "tests" not in Path(name).parts
        and not Path(name).name.startswith("test_")
        and Path(name).name != "conftest.py"
    }


def _names_env_in_code(tree: ast.Module) -> bool:
    """True iff the env name is in a string literal that is not a bare-string statement."""
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    return any(
        isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and _ENV in node.value
        and id(node) not in prose
        for node in ast.walk(tree)
    )


def _calls_helper(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", None)) == _HELPER
        for node in ast.walk(tree)
    )


def test_one_module_reads_the_switch() -> None:
    sources = _non_test_sources()

    assert [name for name, tree in sources.items() if _names_env_in_code(tree)] == [
        "config/settings.py"
    ]
    assert [name for name, tree in sources.items() if _calls_helper(tree)] == [
        "apollo/handlers/done.py"
    ]
