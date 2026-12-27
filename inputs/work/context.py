"""What the models are shown of a work turn besides their instructions."""

from __future__ import annotations

import json
from typing import Any

from inputs.work.reading import Reading
from inputs.work.schema import WorkIn


def work_images(work: WorkIn, photos: list[str]) -> list[str]:
    """Data URLs in the order both prompts state: the sketch, then the photos."""
    return [work.sketch.data_url, *photos] if work.sketch else photos


def earlier_reading(reading: dict[str, Any]) -> str:
    """What a follow-up is told about the work its question refers to."""
    return "Hoot's reading of the drawing and speech in the student's last turn: " + json.dumps(
        reading, ensure_ascii=False
    )


def tutor_hint(
    *, question: str, memory_context: str, fused_lines: list[str], reading: Reading
) -> str:
    """The ``hint`` of the solver. JSON, so student text cannot imitate a payload line."""
    return json.dumps(
        {
            "question": question,
            "earlier_conversation": memory_context,
            "timeline": fused_lines,
            "reading": reading.interpretation(),
        },
        ensure_ascii=False,
    )
