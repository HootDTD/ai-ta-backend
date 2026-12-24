"""The one place that says what an authoring call cost."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from apollo.agent.structured_llm import StructuredLLMError, StructuredResult, call_structured
from apollo.stages.authoring.spend import worst_case_call_usd
from config import models

# A request the provider refused outright. Any other call that reports no usage
# got no answer back and may still have been billed.
_UNBILLED = frozenset({"rate_limited", "bad_request"})


@dataclass(frozen=True)
class Charge:
    purpose: str
    model: str
    tokens_in: int
    tokens_out: int
    cost_usd: Decimal
    latency_ms: int | None
    error_kind: str | None


def paid_call(
    *,
    charges: list[Charge],
    purpose: str,
    client: Any | None = None,
    **call: Any,
) -> StructuredResult:
    """``call_structured`` that appends one ``Charge`` to ``charges`` whatever happens."""
    try:
        result = call_structured(purpose=purpose, client=client, **call)
    except StructuredLLMError as error:
        charges.append(_failed_charge(purpose, error))
        raise
    usage = result.usage
    charges.append(
        Charge(
            purpose,
            usage.model,
            usage.tokens_in,
            usage.tokens_out,
            usage.cost_usd,
            usage.latency_ms,
            None,
        )
    )
    return result


def _failed_charge(purpose: str, error: StructuredLLMError) -> Charge:
    usage = error.usage
    if usage is not None:
        return Charge(
            purpose,
            usage.model,
            usage.tokens_in,
            usage.tokens_out,
            usage.cost_usd,
            usage.latency_ms,
            error.kind,
        )
    cost = Decimal(0) if error.kind in _UNBILLED else worst_case_call_usd(purpose)
    return Charge(purpose, models.STAGE_CALLS[purpose][0], 0, 0, cost, None, error.kind)
