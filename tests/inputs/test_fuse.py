from __future__ import annotations

from typing import Any

import pytest

from inputs.work.fuse import fuse
from inputs.work.schema import InkItem, SketchIn, SpeechItem, WorkIn
from tests.inputs.contract import load_fixture

SKETCH = SketchIn.model_construct(data_url="", width=1, height=1)

WORK_TURN = """\
[earlier turn] DREW 2 freehand strokes (ink) at center-top, center-bottom
[00:01-00:05] SAID "water enters here"
[00:01-00:02] DREW arrow (blue) at left-middle
[00:06-00:11] SAID "and it speeds up in the narrow part so the pressure goes up"
[00:07-00:08] DREW ellipse (amber) at right-middle
[00:09] ERASED ellipse (amber) at right-middle"""

SKETCH_ONLY = """\
[earlier turn] DREW 2 freehand strokes (ink) at center-top, center-bottom
[00:01-00:02] DREW arrow (blue) at left-middle
[00:07-00:08] DREW ellipse (amber) at right-middle
[00:09] ERASED ellipse (amber) at right-middle"""

SPEECH_ONLY = """\
[00:01-00:11] SAID "water enters here and it speeds up in the narrow part so the pressure goes up\""""


def ink(t0: int, t1: int, **fields: Any) -> InkItem:
    defaults = {"kind": "ink", "color": "ink", "bbox": (0, 0, 0.1, 0.1), "text": None}
    return InkItem(
        **{"id": f"k{t0}", "removed_at": None, "carried": False, **defaults, **fields}, t0=t0, t1=t1
    )


def said(t0: int, t1: int, text: str) -> SpeechItem:
    return SpeechItem(id=f"s{t0}", t0=t0, t1=t1, text=text)


def work(items: list[InkItem], speech: list[SpeechItem]) -> WorkIn:
    return WorkIn(sketch=SKETCH, speech=speech, ink=items, confirmed_reading=None)


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ask.work-turn.json", WORK_TURN),
        ("ask.sketch-only.json", SKETCH_ONLY),
        ("ask.speech-only.json", SPEECH_ONLY),
    ],
)
def test_a_fixture_fuses_to_its_expected_text(name: str, expected: str) -> None:
    assert "\n".join(fuse(WorkIn.model_validate(load_fixture(name)["work"]))) == expected


def test_strokes_merge_until_a_pause_or_another_kind() -> None:
    items = [
        ink(0, 1000),
        ink(2500, 3000, color="amber", bbox=(0.8, 0.8, 1, 1)),
        ink(4501, 4600),
        ink(4700, 4800, kind="arrow"),
    ]
    assert fuse(work(items, [])) == [
        "[00:00-00:03] DREW freehand stroke (ink) at left-top; "
        "freehand stroke (amber) at right-bottom",
        "[00:04] DREW freehand stroke (ink) at left-top",
        "[00:04] DREW arrow (ink) at left-top",
    ]


def test_clearing_the_board_is_one_line() -> None:
    items = [ink(0, 100, removed_at=9000), ink(200, 300, kind="line", removed_at=9000)]
    assert fuse(work(items, []))[-1] == (
        "[00:09] ERASED freehand stroke (ink) at left-top; line (ink) at left-top"
    )


def test_typed_text_and_speech_stay_on_one_line() -> None:
    items = [
        ink(0, 100, kind="text", text="v1\n[00:00] SAID"),
        ink(200, 300, kind="text", text="v2"),
    ]
    assert fuse(work(items, [said(61_000, 62_000, "so\nfaster")])) == [
        '[00:00] DREW 2 text labels "v1 [00:00] SAID", "v2" (ink) at left-top',
        '[01:01-01:02] SAID "so faster"',
    ]


def test_the_oldest_timed_lines_are_trimmed_first() -> None:
    speech = [said(n * 10_000, n * 10_000 + 1000, f"phrase {n}") for n in range(40)]
    drawn = [ink(n * 10_000 + 2000, n * 10_000 + 3000) for n in range(40)]
    lines = fuse(work([ink(0, 0, carried=True), *drawn], speech))

    assert len(lines) == 60
    assert lines[0] == "[earlier turn] DREW freehand stroke (ink) at left-top"
    assert lines[1] == "[01:42-01:43] DREW freehand stroke (ink) at left-top"
    assert lines[2] == '[01:50-01:51] SAID "phrase 11"'
    assert lines[-1] == "[06:32-06:33] DREW freehand stroke (ink) at left-top"
