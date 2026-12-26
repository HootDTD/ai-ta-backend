from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from inputs.work.schema import InkItem, SpeechItem, WorkIn

MAX_LINES = 60
INK_PAUSE_MS = 1_500
COLUMNS = ("left", "center", "right")
ROWS = ("top", "middle", "bottom")
SHAPE_NAMES = {
    "ink": "freehand stroke",
    "rect": "rectangle",
    "ellipse": "ellipse",
    "line": "line",
    "arrow": "arrow",
    "text": "text label",
}


@dataclass
class Moment:
    verb: Literal["SAID", "DREW", "ERASED"]
    t0: int
    t1: int
    speech: list[SpeechItem]
    ink: list[InkItem]


def fuse(work: WorkIn) -> list[str]:
    carried = [item for item in work.ink if item.carried]
    header = [f"[earlier turn] DREW {_describe_ink(carried)}"] if carried else []
    timed = [_describe(moment) for moment in _merge(sorted(_moments(work), key=lambda m: m.t0))]
    return header + timed[-(MAX_LINES - len(header)) :]


def _moments(work: WorkIn) -> Iterator[Moment]:
    for segment in work.speech:
        yield Moment("SAID", segment.t0, segment.t1, [segment], [])
    for item in work.ink:
        if not item.carried:
            yield Moment("DREW", item.t0, item.t1, [], [item])
    for item in work.ink:
        if item.removed_at is not None:
            yield Moment("ERASED", item.removed_at, item.removed_at, [], [item])


def _merge(moments: list[Moment]) -> list[Moment]:
    merged: list[Moment] = []
    for moment in moments:
        if merged and _continues(merged[-1], moment):
            merged[-1].t1 = max(merged[-1].t1, moment.t1)
            merged[-1].speech += moment.speech
            merged[-1].ink += moment.ink
        else:
            merged.append(moment)
    return merged


def _continues(earlier: Moment, later: Moment) -> bool:
    if earlier.verb != later.verb:
        return False
    if later.verb == "SAID":
        return True
    if later.t0 - earlier.t1 > INK_PAUSE_MS:
        return False
    return later.verb == "ERASED" or later.ink[0].kind == earlier.ink[0].kind


def _describe(moment: Moment) -> str:
    start, end = _clock(moment.t0), _clock(moment.t1)
    time = start if start == end else f"{start}-{end}"
    if moment.verb == "SAID":
        what = _quote(" ".join(segment.text for segment in moment.speech))
    else:
        what = _describe_ink(moment.ink)
    return f"[{time}] {moment.verb} {what}"


def _describe_ink(items: list[InkItem]) -> str:
    groups: dict[tuple[str, str], list[InkItem]] = {}
    for item in items:
        groups.setdefault((item.kind, item.color), []).append(item)
    return "; ".join(
        _describe_group(SHAPE_NAMES[kind], color, group) for (kind, color), group in groups.items()
    )


def _describe_group(name: str, color: str, items: list[InkItem]) -> str:
    count = name if len(items) == 1 else f"{len(items)} {name}s"
    texts = ", ".join(_quote(item.text) for item in items if item.text)
    positions = ", ".join(dict.fromkeys(_position(item) for item in items))
    return " ".join(part for part in (count, texts, f"({color})", "at", positions) if part)


def _position(item: InkItem) -> str:
    x0, y0, x1, y1 = item.bbox
    return f"{COLUMNS[_third((x0 + x1) / 2)]}-{ROWS[_third((y0 + y1) / 2)]}"


def _third(fraction: float) -> int:
    return min(2, int(fraction * 3))


def _clock(ms: int) -> str:
    minutes, seconds = divmod(ms // 1000, 60)
    return f"{minutes:02}:{seconds:02}"


def _quote(text: str) -> str:
    return f'"{" ".join(text.split())}"'
