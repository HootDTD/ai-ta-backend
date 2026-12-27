from __future__ import annotations

import pytest
from pydantic import ValidationError

from inputs.work.schema import WorkIn
from tests.inputs.contract import FIXTURES, load_fixture

ACCEPTED = [
    "ask.work-turn.json",
    "ask.sketch-only.json",
    "ask.speech-only.json",
    "ask.confirmed-reading.json",
    "live.board-request.json",
    "live.speech-only-request.json",
]
REJECTED = {
    "work.ink-without-sketch.json": ((), "ink_without_sketch"),
    "work.sketch-not-png.json": (("sketch", "data_url"), "sketch_not_png"),
    "work.sketch-too-wide.json": (("sketch", "data_url"), "sketch_too_wide"),
    "work.t0-after-t1.json": (("speech", 0), "t0_after_t1"),
    "work.time-over-limit.json": (("speech", 0, "t1"), "less_than_equal"),
    "work.too-many-ink-items.json": (("ink",), "too_long"),
    "work.too-many-segments.json": (("speech",), "too_long"),
}


@pytest.mark.parametrize("name", ACCEPTED)
def test_accepts_and_keeps_every_field(name: str) -> None:
    work = load_fixture(name)["work"]
    assert WorkIn(**work).model_dump(mode="json") == work


@pytest.mark.parametrize("name", REJECTED)
def test_rejects(name: str) -> None:
    with pytest.raises(ValidationError) as error:
        WorkIn(**load_fixture(name)["work"])
    assert REJECTED[name] in [(item["loc"], item["type"]) for item in error.value.errors()]


def test_every_work_fixture_is_tested() -> None:
    with_work = {path.name for path in FIXTURES.glob("*.json") if "work" in load_fixture(path.name)}
    assert with_work == {*ACCEPTED, *REJECTED}
