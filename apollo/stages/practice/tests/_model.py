"""A fake for ``tutor.call_structured`` and the turns the tutor tests run. No model call."""

from __future__ import annotations

import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from apollo.agent.structured_llm import LLMUsage, StructuredResult
from apollo.stages.practice import tutor
from apollo.stages.practice.tests import _builders
from apollo.stages.script_schema import StoredScript

USAGE = LLMUsage(
    model="gpt-6.2-sol",
    effort="medium",
    tokens_in=1000,
    tokens_in_cached=400,
    tokens_out=100,
    tokens_reasoning=20,
    cost_usd=Decimal("0.0022"),
    latency_ms=900,
    finish_reason="stop",
)


def written(reply: str, **extra: Any) -> dict[str, Any]:
    return {"gives_next_step": True, "reply": reply, **extra}


@dataclass
class FakeModel:
    """Answers each call with the next of ``answers``: a dict, or an error to raise."""

    answers: list[dict[str, Any] | Exception]
    delay: float = 0.0
    calls: list[dict[str, Any]] = field(default_factory=list)

    def __call__(
        self,
        *,
        purpose: str,
        system: str,
        payload: Mapping[str, Any],
        schema_name: str,
        schema: Mapping[str, Any],
    ) -> StructuredResult:
        self.calls.append(
            {"purpose": purpose, "system": system, "payload": dict(payload), "schema": schema}
        )
        time.sleep(self.delay)  # blocks its thread, as the real call does
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return StructuredResult(data=answer, raw="", usage=USAGE)


def turn_context(
    script: StoredScript | None = None, *, message: str = "", **extra: Any
) -> tutor.TurnContext:
    script = script or _builders.fluid()
    return tutor.TurnContext(
        script=script, problem=_builders.facts_of(script), student_message=message, **extra
    )
