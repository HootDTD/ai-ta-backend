"""The spend ledger can only be right if every call leaves a charge."""

from __future__ import annotations

from decimal import Decimal
from types import SimpleNamespace

import pytest

from apollo.agent.structured_llm import StructuredLLMError, StructuredResult
from apollo.stages.authoring.paid import Charge, paid_call
from apollo.stages.authoring.spend import worst_case_call_usd
from apollo.stages.tests.test_script_writer import APITimeoutError, _Client, _reply, _StatusError
from config import models

_SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"]}
_PURPOSE = "cold_solve"
_REPORTED = (1000, 200, Decimal("0.004"))


def _call(client: _Client, charges: list[Charge]) -> StructuredResult:
    return paid_call(
        charges=charges,
        purpose=_PURPOSE,
        client=client,
        system="solve",
        payload={"problem_text": "?"},
        schema_name="solution",
        schema=_SCHEMA,
    )


@pytest.mark.parametrize(
    ("outcome", "kind", "billed"),
    [
        (_reply({"a": "x"}), None, "reported"),
        (_reply({"a": "x"}, finish_reason="length"), "truncated", "reported"),
        (_reply({"a": "x"}, refusal="no"), "refusal", "reported"),
        (_reply("not json"), "invalid_json", "reported"),
        (_reply({"b": "x"}), "schema_mismatch", "reported"),
        (APITimeoutError(), "timeout", "worst case"),
        (ConnectionError("reset"), "transport", "worst case"),
        (_StatusError(429), "rate_limited", "nothing"),
        (_StatusError(400), "bad_request", "nothing"),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_every_call_leaves_exactly_one_charge(
    outcome: SimpleNamespace | Exception, kind: str | None, billed: str
) -> None:
    """Reported usage as reported; a lost call at its worst case; a refused request free."""
    charges: list[Charge] = []

    if kind is None:
        assert _call(_Client(outcome), charges).data == {"a": "x"}
    else:
        with pytest.raises(StructuredLLMError) as raised:
            _call(_Client(outcome), charges)
        assert raised.value.kind == kind

    (charge,) = charges
    assert (charge.purpose, charge.model, charge.error_kind) == (
        _PURPOSE,
        models.STAGE_CALLS[_PURPOSE][0],
        kind,
    )
    expected = {
        "reported": _REPORTED,
        "worst case": (0, 0, worst_case_call_usd(_PURPOSE)),
        "nothing": (0, 0, Decimal(0)),
    }[billed]
    assert (charge.tokens_in, charge.tokens_out, charge.cost_usd) == expected
    assert (charge.latency_ms is None) == (billed != "reported")


def test_a_call_that_is_never_sent_leaves_no_charge() -> None:
    charges: list[Charge] = []

    with pytest.raises(ValueError, match="unknown model call purpose"):
        paid_call(
            charges=charges,
            purpose="nonsense",
            client=_Client(),
            system="s",
            payload={},
            schema_name="n",
            schema=_SCHEMA,
        )

    assert charges == []
