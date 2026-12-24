"""The per-course "grade on reasoning" switch on the Done path (spec rule 18).

A listed course grades with the rule and records its version in the served
provenance and in the stored report. Every other course grades exactly as before.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from apollo.handlers.done import handle_done
from apollo.handlers.tests._done_fixtures import _old_path_patches
from apollo.overseer.transcript_coverage import REASONING_RULE_VERSION
from config.settings import apollo_reasoning_grading_for_course

pytestmark = pytest.mark.unit

_ENV = "APOLLO_REASONING_GRADING_COURSE_IDS"


@dataclass
class _Done:
    out: dict[str, Any]
    gpt: AsyncMock
    jev: AsyncMock
    report: dict[str, Any]


async def _run(*, course_id: int | None = 7, switch: Any = None) -> _Done:
    """One Done over the old-path doubles; the attempt's course is 7."""
    db, _sess, attempt, patches = _old_path_patches()  # type: ignore[no-untyped-call]
    attempt.course_id = course_id
    db.begin_nested.return_value.__aenter__ = AsyncMock(return_value=None)
    db.begin_nested.return_value.__aexit__ = AsyncMock(return_value=False)
    patches = [
        p
        for p in patches
        if getattr(p, "attribute", None) != "compute_transcript_coverage_with_spans"
    ]
    gpt = AsyncMock(return_value=({}, {}))
    jev = AsyncMock(return_value=({}, {}))
    patches += [
        patch("apollo.handlers.done.compute_transcript_coverage_with_spans", new=gpt),
        patch("apollo.handlers.done._jev_coverage", new=jev),
    ]
    if switch is not None:
        patches.append(
            patch("apollo.handlers.done.apollo_reasoning_grading_for_course", new=switch)
        )
    for p in patches:
        p.start()
    try:
        out = await handle_done(db=db, neo=MagicMock(), session_id=11)
    finally:
        for p in reversed(patches):
            p.stop()
    return _Done(out=out, gpt=gpt, jev=jev, report=attempt.diagnostic_report)


def _assert_no_marker(done: _Done) -> None:
    assert "reasoning_rule" not in done.out["grading_provenance"]
    assert "reasoning_rule" not in done.report


@pytest.mark.parametrize("listed", [None, "", "  ", "8, 9"])
async def test_switch_off_passes_no_keyword_and_adds_no_marker(
    monkeypatch: pytest.MonkeyPatch, listed: str | None
) -> None:
    if listed is not None:
        monkeypatch.setenv(_ENV, listed)
    done = await _run()

    done.gpt.assert_awaited_once()
    assert "reasoning_rule" not in done.gpt.await_args_list[0].kwargs
    _assert_no_marker(done)


async def test_switch_on_passes_the_rule_and_records_the_version_in_both_places(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv(_ENV, "7")
    with caplog.at_level(logging.INFO, logger="apollo.handlers.done"):
        done = await _run()

    assert done.gpt.await_args_list[0].kwargs["reasoning_rule"] is True
    assert done.out["grading_provenance"]["reasoning_rule"] == {
        "enabled": True,
        "version": REASONING_RULE_VERSION,
    }
    assert done.report["reasoning_rule"] == REASONING_RULE_VERSION
    assert (
        "apollo_reasoning_rule_applied attempt_id=99 course_id=7 "
        f"version={REASONING_RULE_VERSION}" in caplog.messages
    )


async def test_switch_is_read_once_with_the_attempt_course_id() -> None:
    switch = MagicMock(wraps=apollo_reasoning_grading_for_course)
    await _run(switch=switch)

    switch.assert_called_once_with(7)


@pytest.mark.parametrize(
    "judge_env", [("APOLLO_NODE_JUDGE_JEV_COURSE_IDS", "7"), ("APOLLO_NODE_JUDGE", "jev")]
)
async def test_jev_course_logs_the_rule_is_inert_and_adds_no_marker(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    judge_env: tuple[str, str],
) -> None:
    monkeypatch.setenv(_ENV, "7")
    monkeypatch.setenv(*judge_env)
    with caplog.at_level(logging.INFO, logger="apollo.handlers.done"):
        done = await _run()

    done.jev.assert_awaited_once()
    done.gpt.assert_not_awaited()
    assert "apollo_reasoning_rule_inert judge=jev attempt_id=99 course_id=7" in caplog.messages
    assert not [m for m in caplog.messages if m.startswith("apollo_reasoning_rule_applied")]
    _assert_no_marker(done)


async def test_attempt_without_a_course_id_grades_as_today(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_ENV, "7")
    done = await _run(course_id=None)

    done.gpt.assert_awaited_once()
    assert "reasoning_rule" not in done.gpt.await_args_list[0].kwargs
    _assert_no_marker(done)


async def _second_done(report: dict[str, Any]) -> dict[str, Any]:
    """Done on an already graded attempt whose stored report is ``report``."""
    db, sess, attempt, patches = _old_path_patches()  # type: ignore[no-untyped-call]
    attempt.course_id = 7
    attempt.result = "graded"
    attempt.diagnostic_report = report
    attempts = MagicMock()
    attempts.scalars.return_value.first.return_value = attempt
    db.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one=MagicMock(return_value=sess)),
            attempts,
            MagicMock(scalar_one_or_none=MagicMock(return_value=MagicMock(xp_total=140))),
        ]
    )
    # The replay computes its own zero-delta XP envelope, so the fixed stub goes.
    patches = [p for p in patches if getattr(p, "attribute", None) != "compute_progress_envelope"]
    for p in patches:
        p.start()
    try:
        return await handle_done(db=db, neo=MagicMock(), session_id=11)
    finally:
        for p in reversed(patches):
            p.stop()


async def test_stored_grade_replay_keeps_todays_payload_shape(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(_ENV, "7")
    today: dict[str, Any] = {
        "narrative": "You explained continuity well.",
        "rubric": {"overall": {"score": 71, "letter": "B-"}},
        "coverage": {"per_step": {"a": "covered"}},
        "served_overall": {"score": 71, "letter": "B-"},
    }

    marked = await _second_done({**today, "reasoning_rule": REASONING_RULE_VERSION})

    assert marked["already_graded"] is True
    assert marked == await _second_done(today)
