"""The stored state of one practice attempt (contracts 6.3).

Lives in ``app.stage_attempts.practice_state``. Step and check indexes are
0-based here; everything sent to a client is 1-based.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from apollo.stages.script_schema import StoredScript

STATE_VERSION: Literal[1] = 1
TURN_LIMIT = 60
MISS_LIMIT = 2
HINT_LIMIT = 3  # Coached, for the whole attempt
# Free re-asks in a row on one step; the next one shows the step instead.
MAX_REASKS = 2

Outcome = Literal["own", "hint", "shown"]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, populate_by_name=True)


class ReportedValue(_Model):
    """A number the student gave: ``text`` as written, ``value`` in the check's unit,
    or ``None`` when only the judge could read it."""

    text: str
    value: str | None
    unit: str | None


class EarlyValue(ReportedValue):
    """A result of a later step, kept until that step is reached."""

    turn_index: int  # the attempt's turn that gave it


class StepSources(_Model):
    chunk_ids: list[int] = Field(default_factory=list)
    markers: list[str] = Field(default_factory=list)


class StepState(_Model):
    misses: int = 0
    reasks: int = 0
    hints: int = 0
    nudged: bool = False
    formula_revealed: bool = False
    reason_ok: bool = False
    retried: bool = False
    mistake_said: bool = False
    needs_reason: bool = False  # every check met, the reason still owed
    own_route: bool = False
    outcome: Outcome | None = None
    reported: dict[str, ReportedValue] = Field(default_factory=dict)  # by check symbol
    met: list[int] = Field(default_factory=list)  # check indexes already satisfied
    sources: StepSources | None = None  # None until the step's lookup has run


class Plan(_Model):
    stated: bool = False
    accepted: bool = False


class Dropped(_Model):
    from_stage: int = Field(alias="from")
    to: int
    at_step: int


class Summary(_Model):
    steps_total: int
    shown: int = 0
    hinted_or_retried: int = 0


class PracticeState(_Model):
    v: Literal[1] = STATE_VERSION
    script_sha: str
    step_names: list[str]
    current: int | None  # None in Coached and once every step is done
    done_steps: list[int] = Field(default_factory=list)
    steps: list[StepState]
    early: dict[str, EarlyValue] = Field(default_factory=dict)  # by check symbol
    hints_used: int = 0
    plan: Plan = Field(default_factory=Plan)
    dropped: list[Dropped] = Field(default_factory=list)
    turns: int = 0
    summary: Summary
    recap: dict[str, Any] | None = None


def new_state(script: StoredScript, script_sha: str) -> PracticeState:
    return PracticeState(
        script_sha=script_sha,
        step_names=[step.name for step in script.steps],
        current=0,
        steps=[StepState() for _ in script.steps],
        summary=Summary(steps_total=len(script.steps)),
    )


def load_state(raw: Mapping[str, Any] | None) -> PracticeState | None:
    """``None`` for the empty object a new stage row holds."""
    if not raw:
        return None
    return PracticeState.model_validate(raw)


def dump_state(state: PracticeState) -> dict[str, Any]:
    return state.model_dump(mode="json", by_alias=True)


def build_summary(state: PracticeState) -> Summary:
    return Summary(
        steps_total=len(state.steps),
        shown=sum(step.outcome == "shown" for step in state.steps),
        hinted_or_retried=sum(step.outcome == "hint" or step.retried for step in state.steps),
    )
