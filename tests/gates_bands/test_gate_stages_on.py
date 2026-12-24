"""Rule 2: turning stages on changes no byte of a Teach Apollo (stage 4) grade."""

from __future__ import annotations

import pytest

from config.settings import APOLLO_STAGES_ENV_NAMES, apollo_stages_enabled_for_course
from tests.gates_bands import _baseline
from tests.gates_p32._harness import GateRun

pytestmark = pytest.mark.unit

# The course of the Done harness's session (apollo/handlers/tests/_done_fixtures).
_HARNESS_COURSE_ID = 7


@pytest.mark.parametrize("case", _baseline.CASES, ids=[case.case_id for case in _baseline.CASES])
async def test_stage4_with_stages_on_four_blobs_equal_off(
    monkeypatch: pytest.MonkeyPatch, case: _baseline.Case
) -> None:
    for name in APOLLO_STAGES_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    off: GateRun = await _baseline.run_case(monkeypatch, case)

    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(_HARNESS_COURSE_ID))
    assert apollo_stages_enabled_for_course(_HARNESS_COURSE_ID)
    on: GateRun = await _baseline.run_case(monkeypatch, case)

    blobs_off, blobs_on = _baseline.blobs_of(off), _baseline.blobs_of(on)
    for name in _baseline.BLOB_NAMES:
        assert _baseline.diff_paths(blobs_off[name], blobs_on[name]) == [], name
