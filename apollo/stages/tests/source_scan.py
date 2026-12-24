"""The source files the AST rules of module S read."""

from __future__ import annotations

from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def scanned_files(pattern: str) -> list[Path]:
    """Files under the repo matching ``pattern``, tests excluded."""
    return [
        path
        for path in REPO.glob(pattern)
        if "tests" not in path.relative_to(REPO).parts
        and not path.name.startswith("test_")
        and path.name != "conftest.py"
    ]
