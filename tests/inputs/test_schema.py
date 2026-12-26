from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from inputs.work.schema import InkItem, SpeechItem, WorkIn
from tests.inputs.contract import load_fixture

INK = load_fixture("ask.work-turn.json")["work"]["ink"][-1]


def error_types(error: pytest.ExceptionInfo[ValidationError]) -> list[str]:
    return [item["type"] for item in error.value.errors()]


@pytest.mark.parametrize(("t0", "t1"), [(0, 0), (3_600_000, 3_600_000)])
def test_times_at_their_limits_are_accepted(t0: int, t1: int) -> None:
    SpeechItem(id="s1", t0=t0, t1=t1, text="so")


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"t0": -1}, "greater_than_equal"),
        ({"removed_at": 3_600_001}, "less_than_equal"),
        ({"bbox": [0, 0, 1.01, 1]}, "less_than_equal"),
        ({"bbox": [0, 0, 1]}, "missing"),
        ({"kind": "photo"}, "literal_error"),
        ({"color": "pink"}, "literal_error"),
    ],
)
def test_ink_outside_its_limits_is_refused(change: dict[str, Any], expected: str) -> None:
    InkItem(**INK)
    with pytest.raises(ValidationError) as error:
        InkItem(**(INK | change))
    assert error_types(error) == [expected]


@pytest.mark.parametrize(("field", "limit"), [("ink", 2_000), ("speech", 500)])
def test_a_work_turn_holds_items_up_to_the_limit(field: str, limit: int) -> None:
    work = load_fixture("ask.work-turn.json")["work"]
    item = work[field][0]
    WorkIn(**(work | {field: [item] * limit}))
    with pytest.raises(ValidationError) as error:
        WorkIn(**(work | {field: [item] * (limit + 1)}))
    assert error_types(error) == ["too_long"]
