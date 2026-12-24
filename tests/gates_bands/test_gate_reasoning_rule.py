"""Spec rule 18: the grade-on-reasoning switch changes no blob beyond its two markers.

Both arms of each comparison are runs of this build, so the only free variable is
``APOLLO_REASONING_GRADING_COURSE_IDS``. The harness's attempt is in course 7 and
its verdict is recorded, so the grade, the topics and the XP cannot move here.
"""

from __future__ import annotations

from typing import Any

import pytest

from tests.gates_bands import _baseline

pytestmark = pytest.mark.unit

_ENV = "APOLLO_REASONING_GRADING_COURSE_IDS"

_MARKER_PATHS: dict[str, set[tuple[str, str]]] = {
    "student_response": {("grading_provenance.reasoning_rule", "added")},
    "diagnostic_report": {("reasoning_rule", "added")},
    "score_details": set(),
    "artifact": set(),
}


async def _diffs(
    monkeypatch: pytest.MonkeyPatch, case: _baseline.Case, listed: str
) -> dict[str, set[tuple[str, str]]]:
    """Per blob, how a run with ``listed`` courses differs from one with no switch."""
    monkeypatch.delenv(_ENV, raising=False)
    off: dict[str, Any] = _baseline.blobs_of(await _baseline.run_case(monkeypatch, case))
    monkeypatch.setenv(_ENV, listed)
    on = _baseline.blobs_of(await _baseline.run_case(monkeypatch, case))
    return {name: set(_baseline.diff_paths(off[name], on[name])) for name in _baseline.BLOB_NAMES}


@pytest.mark.parametrize("case", _baseline.CASES, ids=lambda case: case.case_id)
async def test_unlisted_course_four_blobs_equal_off(
    monkeypatch: pytest.MonkeyPatch, case: _baseline.Case
) -> None:
    assert await _diffs(monkeypatch, case, "8") == {name: set() for name in _baseline.BLOB_NAMES}


@pytest.mark.parametrize("case", _baseline.CASES, ids=lambda case: case.case_id)
async def test_listed_course_adds_only_the_two_markers(
    monkeypatch: pytest.MonkeyPatch, case: _baseline.Case
) -> None:
    assert await _diffs(monkeypatch, case, "7") == _MARKER_PATHS
