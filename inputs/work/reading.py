from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from inputs.work.schema import ConfirmedReading

QUERY_PART_CHARS = 300


class ReadingLine(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str
    confidence: Literal["high", "low"]


class Reading(BaseModel):
    model_config = ConfigDict(extra="forbid")

    summary: str
    lines: list[ReadingLine]
    diagram: list[str]
    conflicts: list[str]
    topics: list[str]
    readable: bool

    def interpretation(self) -> dict[str, Any]:
        return self.model_dump(include={"summary", "lines", "diagram", "conflicts"})


def corrected_reading(confirmed: ConfirmedReading) -> Reading:
    return Reading(
        summary=f"Corrected by you: {'; '.join([*confirmed.diagram, *confirmed.lines])}",
        lines=[ReadingLine(text=line, confidence="high") for line in confirmed.lines],
        diagram=confirmed.diagram,
        conflicts=[],
        topics=[],
        readable=True,
    )


def retrieval_query(question: str, reading: Reading) -> str:
    topics = " ".join(reading.topics) or reading.summary
    return f"{question[:QUERY_PART_CHARS]} {topics[:QUERY_PART_CHARS]}".strip()
