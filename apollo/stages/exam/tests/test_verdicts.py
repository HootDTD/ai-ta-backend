"""``require_every_verdict``: an Exam grade never drops or invents an idea (rules 17, 19)."""

from __future__ import annotations

import asyncio
import copy
import logging
from typing import Any, cast
from unittest.mock import AsyncMock

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from apollo.errors import CoverageGradingError
from apollo.overseer.coverage_contract import CoverageVerdict, validate_coverage_verdict
from apollo.stages.exam.verdicts import require_every_verdict

_OPTIONAL = ("basis", "hoot_assisted", "wrongness")
Pass = tuple[CoverageVerdict, dict[str, str]]


def _pass(ids: set[str], *, mark: str = "first", maps: tuple[str, ...] = _OPTIONAL) -> Pass:
    """A grader pass over ``ids`` whose every value shows which pass it came from."""
    first = mark == "first"
    score = 1.0 if first else 0.0
    verdict: dict[str, Any] = {
        "per_step": {i: "covered" if first else "missing" for i in ids},
        "procedure_scores": {i: score for i in ids},
        "confidences": {i: score for i in ids},
        "negotiation_counts": {
            "dual": 0,
            "disputed": 0,
            "paraphrased": 0 if first else 9,
            "skipped": 0,
        },
    }
    values: dict[str, Any] = {
        "basis": "stated" if first else "absent",
        "hoot_assisted": first,
        "wrongness": {"contradicted": first, "corrected_later": False, "prompted": False},
    }
    for key in maps:
        verdict[key] = {i: values[key] for i in ids}
    return cast(CoverageVerdict, verdict), {i: f"{mark}:{i}" for i in ids}


async def _require(first: Pass, readjudicate: AsyncMock, graded_ids: set[str]) -> Pass:
    return await require_every_verdict(
        *first, graded_ids=graded_ids, readjudicate=readjudicate, attempt_id=7
    )


async def test_complete_coverage_is_returned_unchanged_with_no_second_call() -> None:
    first = _pass({"a", "b"})
    readjudicate = AsyncMock()

    coverage, spans = await _require(first, readjudicate, {"a", "b"})

    assert coverage is first[0]
    assert spans is first[1]
    readjudicate.assert_not_awaited()


_IDS = st.sets(st.sampled_from("abcdefgh"))


@given(graded=_IDS, first_ids=_IDS, second_ids=_IDS)
@example(graded={"a", "b"}, first_ids={"a"}, second_ids={"a", "b", "c"})
def test_only_missing_ids_are_merged(
    graded: set[str], first_ids: set[str], second_ids: set[str]
) -> None:
    first = _pass(first_ids)
    second = _pass(second_ids, mark="second")
    before = copy.deepcopy((first, second))
    readjudicate = AsyncMock(return_value=second)
    missing = graded - first_ids

    if missing - second_ids:
        with pytest.raises(CoverageGradingError):
            asyncio.run(_require(first, readjudicate, graded))
    else:
        coverage, spans = asyncio.run(_require(first, readjudicate, graded))
        filled: dict[str, Any] = dict(coverage)
        for key in ("per_step", "procedure_scores", "confidences", *_OPTIONAL):
            assert filled[key] == {
                **cast(dict[str, Any], first[0])[key],
                **{i: cast(dict[str, Any], second[0])[key][i] for i in missing},
            }
        assert spans == {**first[1], **{i: second[1][i] for i in missing}}

    assert (first, second) == before


@pytest.mark.parametrize("maps", [(), *[(key,) for key in _OPTIONAL], _OPTIONAL])
async def test_merged_verdict_passes_validate_coverage_verdict(maps: tuple[str, ...]) -> None:
    second = _pass({"b"}, mark="second")

    coverage, _ = await _require(
        _pass({"a"}, maps=maps), AsyncMock(return_value=second), {"a", "b"}
    )

    validate_coverage_verdict(coverage)
    # An optional map the first pass did not have is not started by the second.
    assert set(coverage) & set(_OPTIONAL) == set(maps)


async def test_negotiation_counts_come_from_the_first_pass() -> None:
    first = _pass({"a"})
    second = _pass({"b"}, mark="second")

    coverage, _ = await _require(first, AsyncMock(return_value=second), {"a", "b"})

    assert coverage["negotiation_counts"] == first[0]["negotiation_counts"]


async def test_still_missing_raises_without_node_ids_in_last_error(
    caplog: pytest.LogCaptureFixture,
) -> None:
    readjudicate = AsyncMock(return_value=_pass(set(), mark="second"))

    with caplog.at_level(logging.ERROR), pytest.raises(CoverageGradingError) as raised:
        await _require(_pass({"a"}), readjudicate, {"a", "proc.secret_step"})

    assert raised.value.stage == "exam_missing_verdict"
    # The 503 body sends last_error to the browser; a node id names the solution.
    assert raised.value.last_error == "1 ideas without a verdict"
    assert "proc.secret_step" in caplog.text
    assert "attempt_id=7" in caplog.text


async def test_second_pass_runs_at_most_once() -> None:
    readjudicate = AsyncMock(return_value=_pass({"b"}, mark="second"))

    with pytest.raises(CoverageGradingError):
        await _require(_pass({"a"}), readjudicate, {"a", "b", "c"})

    readjudicate.assert_awaited_once_with()


async def test_a_successful_second_pass_is_logged_with_counts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    readjudicate = AsyncMock(return_value=_pass({"b"}, mark="second"))

    with caplog.at_level(logging.INFO, logger="apollo.stages.exam.verdicts"):
        await _require(_pass({"a"}), readjudicate, {"a", "b"})

    assert "attempt_id=7 filled=1 graded=2" in caplog.text
