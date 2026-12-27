from __future__ import annotations

from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field, model_validator
from pydantic_core import PydanticCustomError

from inputs.work.limits import INK_ITEMS, SEGMENTS, SKETCH_EDGE_PX, TIME_MS, check_sketch

Time = Annotated[int, Field(ge=0, le=TIME_MS)]
Fraction = Annotated[float, Field(ge=0, le=1)]
Edge = Annotated[int, Field(gt=0, le=SKETCH_EDGE_PX)]


class SketchIn(BaseModel):
    data_url: Annotated[str, AfterValidator(check_sketch)]
    width: Edge
    height: Edge


class TimedItem(BaseModel):
    id: str
    t0: Time
    t1: Time

    @model_validator(mode="after")
    def starts_before_it_ends(self) -> TimedItem:
        if self.t0 > self.t1:
            raise PydanticCustomError("t0_after_t1", "The item ends before it starts")
        return self


class SpeechItem(TimedItem):
    text: str


class InkItem(TimedItem):
    kind: Literal["ink", "rect", "ellipse", "line", "arrow", "text"]
    color: Literal["ink", "grey", "blue", "red", "green", "amber", "violet"]
    bbox: tuple[Fraction, Fraction, Fraction, Fraction]
    text: str | None
    removed_at: Time | None
    carried: bool


class ConfirmedReading(BaseModel):
    lines: list[str]
    diagram: list[str]


class WorkIn(BaseModel):
    sketch: SketchIn | None
    speech: Annotated[list[SpeechItem], Field(max_length=SEGMENTS)]
    ink: Annotated[list[InkItem], Field(max_length=INK_ITEMS)]
    confirmed_reading: ConfirmedReading | None

    @model_validator(mode="after")
    def ink_needs_a_sketch(self) -> WorkIn:
        if self.ink and self.sketch is None:
            raise PydanticCustomError("ink_without_sketch", "Ink was sent without a sketch")
        return self
