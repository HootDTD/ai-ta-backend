"""Rule 1: with the stages latch off, Apollo does exactly what it did before.

The conftests scrub every stage switch, so the latch is off here. How the
baseline is recorded, and when it may be recaptured, is in ``_off_baseline``.
"""

from __future__ import annotations

import os

import pytest

from apollo.stages.tests._off_baseline import KEYS, capture, load_baseline, record


@pytest.mark.parametrize("key", KEYS)
def test_latch_off_zero_new_statements_and_identical_payloads(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert record(key, monkeypatch) == load_baseline()["records"][key]


@pytest.mark.skipif(
    os.environ.get("APOLLO_STAGES_CAPTURE_BASELINE") != "1",
    reason="records the baseline; see _off_baseline before setting the variable",
)
def test_capture_off_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    capture(monkeypatch)
