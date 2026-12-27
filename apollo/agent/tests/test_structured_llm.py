"""``call_structured``: the only way new code calls a chat model (contracts 2.3)."""

from __future__ import annotations

import json
import logging
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest

from apollo.agent import structured_llm
from apollo.agent.structured_llm import StructuredLLMError, call_structured
from config import models

_MODEL = "test-model"
_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["verdict", "steps", "note"],
    "properties": {
        "verdict": {"type": "string", "enum": ["yes", "no"]},
        "steps": {"type": "array", "items": {"$ref": "#/$defs/step"}},
        "note": {"anyOf": [{"type": "null"}, {"type": "string", "const": "SECRET-NOTE"}]},
    },
    "$defs": {
        "step": {
            "type": "object",
            "additionalProperties": False,
            "required": ["id", "value"],
            "properties": {
                "id": {"type": "integer"},
                "value": {"type": ["number", "null"]},
            },
        }
    },
}
_GOOD: dict[str, Any] = {"verdict": "yes", "steps": [{"id": 1, "value": 2.5}], "note": None}


@pytest.fixture(autouse=True)
def _pins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(models, "STAGE_CALLS", {"probe": (_MODEL, "low", 800, 15.0)})
    monkeypatch.setattr(
        models,
        "STAGE_MODEL_PRICES_USD_PER_MTOK",
        {_MODEL: (Decimal("2"), Decimal("0.10"), Decimal("10"))},
    )


def _response(
    content: str | None = None,
    *,
    finish_reason: str = "stop",
    refusal: str | None = None,
) -> SimpleNamespace:
    message = SimpleNamespace(
        content=json.dumps(_GOOD) if content is None else content, refusal=refusal
    )
    usage = SimpleNamespace(
        prompt_tokens=1000,
        completion_tokens=200,
        prompt_tokens_details=SimpleNamespace(cached_tokens=400),
        completion_tokens_details=SimpleNamespace(reasoning_tokens=50),
    )
    return SimpleNamespace(
        choices=[SimpleNamespace(message=message, finish_reason=finish_reason)], usage=usage
    )


class _Client:
    def __init__(self, outcome: SimpleNamespace | Exception) -> None:
        self.outcome = outcome
        self.sent: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.sent.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


def _call(client: Any, **overrides: Any) -> structured_llm.StructuredResult:
    arguments: dict[str, Any] = {
        "purpose": "probe",
        "system": "SECRET-SYSTEM",
        "payload": {"student": "SECRET-PAYLOAD é"},
        "schema_name": "verdict",
        "schema": _SCHEMA,
        "client": client,
    }
    return call_structured(**(arguments | overrides))


# The SDK's class names, defined here because the test stub of openai has none.
class APIConnectionError(Exception):
    pass


class APITimeoutError(APIConnectionError):
    pass


class _ReadTimeout(APITimeoutError):
    pass


class APIStatusError(Exception):
    def __init__(self, status_code: int) -> None:
        super().__init__(f"SECRET-EXCEPTION {status_code} " + "x" * 400)
        self.status_code = status_code


class RateLimitError(APIStatusError):
    pass


def test_sends_exactly_the_pinned_request() -> None:
    client = _Client(_response())

    result = _call(client)

    assert client.sent == [
        {
            "model": _MODEL,
            "messages": [
                {"role": "system", "content": "SECRET-SYSTEM"},
                {"role": "user", "content": '{"student": "SECRET-PAYLOAD é"}'},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "verdict", "strict": True, "schema": _SCHEMA},
            },
            "reasoning_effort": "low",
            "max_completion_tokens": 800,
            "timeout": 15.0,
        }
    ]
    assert result.data == _GOOD
    assert result.raw == json.dumps(_GOOD)


def test_images_follow_the_payload_in_their_order() -> None:
    client = _Client(_response())

    _call(client, images=["data:image/png;base64,AAAA", "data:image/png;base64,BBBB"])

    assert client.sent[0]["messages"][1]["content"] == [
        {"type": "text", "text": '{"student": "SECRET-PAYLOAD é"}'},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,AAAA"}},
        {"type": "image_url", "image_url": {"url": "data:image/png;base64,BBBB"}},
    ]


@pytest.mark.parametrize("purpose", ["nope", "unpriced"])
def test_unknown_purpose_and_unpriced_model_raise_before_any_client_is_built(
    purpose: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(models.STAGE_CALLS, "unpriced", ("no-price-model", "low", 1, 1.0))

    def _explode() -> None:
        raise AssertionError("a client was built")

    monkeypatch.setattr(structured_llm, "bounded_client", _explode)

    with pytest.raises(ValueError, match="nope|no-price-model"):
        _call(None, purpose=purpose)


def test_cost_uses_cached_input_price() -> None:
    usage = _call(_Client(_response())).usage

    assert (usage.model, usage.effort, usage.finish_reason) == (_MODEL, "low", "stop")
    assert (usage.tokens_in, usage.tokens_in_cached) == (1000, 400)
    assert (usage.tokens_out, usage.tokens_reasoning) == (200, 50)
    # 600 uncached at $2, 400 cached at $0.10, 200 out at $10, per million.
    assert usage.cost_usd == Decimal("0.00324")
    assert usage.latency_ms >= 0


def test_missing_usage_fields_read_as_zero() -> None:
    response = _response()
    response.usage = None

    usage = _call(_Client(response)).usage

    assert (usage.tokens_in, usage.tokens_in_cached, usage.tokens_out) == (0, 0, 0)
    assert usage.tokens_reasoning == 0
    assert usage.cost_usd == 0


@pytest.mark.parametrize(
    ("outcome", "kind"),
    [
        (APITimeoutError("t"), "timeout"),
        (_ReadTimeout("t"), "timeout"),
        (APIConnectionError("c"), "transport"),
        (APIStatusError(503), "transport"),
        (RuntimeError("?"), "transport"),
        (RateLimitError(429), "rate_limited"),
        (APIStatusError(429), "rate_limited"),
        (APIStatusError(400), "bad_request"),
        (APIStatusError(404), "bad_request"),
        (_response(finish_reason="length"), "truncated"),
        (_response("", refusal="I will not", finish_reason="length"), "refusal"),
        (_response("not json"), "invalid_json"),
        (_response("[1]"), "invalid_json"),
        (_response("{}"), "schema_mismatch"),
    ],
)
def test_each_failure_kind_is_classified(outcome: SimpleNamespace | Exception, kind: str) -> None:
    with pytest.raises(StructuredLLMError) as raised:
        _call(_Client(outcome))

    assert raised.value.kind == kind
    assert len(raised.value.detail) <= 300
    if isinstance(outcome, Exception):
        assert raised.value.__cause__ is outcome
        assert raised.value.usage is None


@pytest.mark.parametrize(
    "response",
    [
        _response(finish_reason="length"),
        _response("", refusal="no"),
        _response("{"),
        _response("{}"),
    ],
    ids=["truncated", "refusal", "invalid_json", "schema_mismatch"],
)
def test_truncated_and_refused_calls_still_report_usage(response: SimpleNamespace) -> None:
    with pytest.raises(StructuredLLMError) as raised:
        _call(_Client(response))

    assert raised.value.usage is not None
    assert raised.value.usage.cost_usd == Decimal("0.00324")


@pytest.mark.parametrize(
    ("change", "where"),
    [
        ({"verdict": "maybe"}, "$.verdict"),
        ({"verdict": 1}, "$.verdict"),
        ({"steps": [{"id": 1, "value": 1}, {"id": 2, "value": "2"}]}, "$.steps[1].value"),
        ({"steps": [{"id": True, "value": None}]}, "$.steps[0].id"),
        ({"steps": [{"id": 1, "value": None, "extra": 0}]}, "$.steps[0]"),
        ({"steps": [{"id": 1}]}, "$.steps[0]"),
        ({"steps": {}}, "$.steps"),
        ({"note": "other"}, "$.note"),
        ({"surplus": 1}, "$"),
    ],
)
def test_schema_mismatch_nested_enum_extra_key_and_missing_key(
    change: dict[str, Any], where: str
) -> None:
    with pytest.raises(StructuredLLMError) as raised:
        _call(_Client(_response(json.dumps(_GOOD | change))))

    assert raised.value.kind == "schema_mismatch"
    assert raised.value.detail.startswith(f"{where}: ")


def test_nullable_and_const_branches_are_accepted() -> None:
    data = _GOOD | {"steps": [{"id": 0, "value": None}], "note": "SECRET-NOTE"}

    assert _call(_Client(_response(json.dumps(data)))).data == data


@pytest.mark.parametrize(
    ("outcome", "expected"),
    [
        (
            _response(json.dumps(_GOOD | {"note": "SECRET-NOTE"})),
            (
                logging.INFO,
                "llm_call purpose=probe model=test-model effort=low in=1000 cached=400 "
                "out=200 reasoning=50 cost_usd=0.00324 latency_ms=250 finish=stop",
            ),
        ),
        (
            _response("SECRET-COMPLETION"),
            (
                logging.WARNING,
                "llm_call_failed purpose=probe model=test-model kind=invalid_json "
                "error=JSONDecodeError status=none in=1000 cached=400 out=200 reasoning=50 "
                "cost_usd=0.00324 latency_ms=250 finish=stop",
            ),
        ),
        (
            APIStatusError(400),
            (
                logging.WARNING,
                "llm_call_failed purpose=probe model=test-model kind=bad_request "
                "error=APIStatusError status=400",
            ),
        ),
    ],
    ids=["success", "billed_failure", "sdk_failure"],
)
def test_log_message_text_carries_numbers_and_no_bodies(
    outcome: SimpleNamespace | Exception,
    expected: tuple[int, str],
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ticks = iter([10.0, 10.25])
    monkeypatch.setattr(structured_llm, "time", SimpleNamespace(monotonic=lambda: next(ticks)))

    with caplog.at_level(logging.INFO, logger=structured_llm.__name__):
        try:
            _call(_Client(outcome))
        except StructuredLLMError:
            pass

    assert [(r.levelno, r.getMessage()) for r in caplog.records] == [expected]
    assert "SECRET" not in caplog.text


def test_default_client_disables_sdk_retries(monkeypatch: pytest.MonkeyPatch) -> None:
    client = _Client(_response())
    retries: list[int] = []

    def _with_options(*, max_retries: int) -> _Client:
        retries.append(max_retries)
        return client

    monkeypatch.setattr(
        structured_llm, "bounded_client", lambda: SimpleNamespace(with_options=_with_options)
    )

    _call(None)
    _call(None, max_retries=2)

    assert retries == [0, 2]
    assert len(client.sent) == 2
