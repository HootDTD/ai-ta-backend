from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from inputs.work.schema import WorkIn


class ObserveRequest(BaseModel):
    search_space_id: int = Field(..., gt=0)
    seq: int
    asked: bool
    impasse: bool
    work: WorkIn
    recent_reactions: list[str]


class Observation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["quiet", "acknowledge", "hint"]
    text: str
    target: str | None


class AskedObservation(Observation):
    action: Literal["acknowledge", "hint"]
