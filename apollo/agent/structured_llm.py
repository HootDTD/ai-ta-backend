"""The one way new code calls a chat model: strict JSON in, checked JSON out."""

from __future__ import annotations

import json
import logging
import time
import traceback
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from apollo.agent._llm import bounded_client
from config import models

_LOG = logging.getLogger(__name__)

_DETAIL_CHARS = 300

ErrorKind = Literal[
    "timeout",
    "transport",
    "rate_limited",
    "bad_request",
    "truncated",
    "refusal",
    "invalid_json",
    "schema_mismatch",
]


@dataclass(frozen=True)
class LLMUsage:
    model: str
    effort: str
    tokens_in: int
    tokens_in_cached: int
    tokens_out: int
    tokens_reasoning: int
    cost_usd: Decimal
    latency_ms: int
    finish_reason: str | None


@dataclass(frozen=True)
class StructuredResult:
    data: dict[str, Any]
    raw: str
    usage: LLMUsage


class StructuredLLMError(Exception):
    """A failed call. ``usage`` is set whenever a response came back and was billed."""

    def __init__(self, kind: ErrorKind, *, usage: LLMUsage | None = None, detail: str = "") -> None:
        self.kind = kind
        self.usage = usage
        self.detail = detail[:_DETAIL_CHARS]
        super().__init__(f"{kind}: {self.detail}")


def error_label(exc: BaseException) -> tuple[str, str]:
    """``(class name, kind)`` of a failure, for a log line.

    Never the exception's own text or traceback. ``kind`` is that of the ``StructuredLLMError`` behind ``exc``, else
    ``none``.
    """
    cause: BaseException | None = exc
    while cause is not None and not isinstance(cause, StructuredLLMError):
        cause = cause.__cause__ or cause.__context__
    return type(exc).__name__, cause.kind if cause else "none"


def error_frames(exc: BaseException) -> str:
    """Where a failure happened, for a log line: ``file:line function`` of each frame, causes last.

    Never an exception's message, a source line or a local value.
    """
    frames: list[str] = []
    seen: set[int] = set()
    cause: BaseException | None = exc
    while cause is not None and id(cause) not in seen:
        seen.add(id(cause))
        frames += [
            f"{frame.f_code.co_filename}:{line} {frame.f_code.co_name}"
            for frame, line in traceback.walk_tb(cause.__traceback__)
        ]
        cause = cause.__cause__ or cause.__context__
    return " | ".join(frames) or "none"


def call_structured(
    *,
    purpose: str,
    system: str,
    payload: Mapping[str, Any],
    schema_name: str,
    schema: Mapping[str, Any],
    images: Sequence[str] = (),
    max_retries: int = 0,
    client: Any | None = None,
) -> StructuredResult:
    """One blocking call pinned by ``STAGE_CALLS[purpose]``; async callers use a thread.

    ``images`` are image URLs or data URLs, sent after the payload in their order.

    Raises ``ValueError`` for an unknown purpose or an unpriced model, before
    anything is sent, and ``StructuredLLMError`` for every failed call.
    """
    pinned = models.STAGE_CALLS.get(purpose)
    if pinned is None:
        raise ValueError(f"unknown model call purpose: {purpose!r}")
    model, effort, max_tokens, timeout_s = pinned
    prices = models.STAGE_MODEL_PRICES_USD_PER_MTOK.get(model)
    if prices is None:
        raise ValueError(f"no price for model {model!r}")
    api: Any = (
        client if client is not None else bounded_client().with_options(max_retries=max_retries)
    )

    started = time.monotonic()
    try:
        content: Any = json.dumps(payload, ensure_ascii=False)
        if images:
            content = [
                {"type": "text", "text": content},
                *({"type": "image_url", "image_url": {"url": url}} for url in images),
            ]
        response = api.chat.completions.create(
            model=model,
            messages=[
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            response_format={
                "type": "json_schema",
                "json_schema": {"name": schema_name, "strict": True, "schema": schema},
            },
            reasoning_effort=effort,
            max_completion_tokens=max_tokens,
            timeout=timeout_s,
        )
    except Exception as exc:
        error = StructuredLLMError(_classify(exc), detail=str(exc))
        _log_failure(purpose, model, error, exc)
        raise error from exc
    latency_ms = round((time.monotonic() - started) * 1000)

    choice = response.choices[0]
    usage = _usage(
        response.usage,
        prices,
        model=model,
        effort=effort,
        latency_ms=latency_ms,
        finish_reason=choice.finish_reason,
    )
    try:
        data, raw = _read(choice, schema, usage)
    except StructuredLLMError as error:
        _log_failure(purpose, model, error, error.__cause__)
        raise

    _LOG.info("llm_call purpose=%s model=%s effort=%s %s", purpose, model, effort, _numbers(usage))
    return StructuredResult(data=data, raw=raw, usage=usage)


def _classify(exc: Exception) -> ErrorKind:
    # By name and status: the test stub of openai has no error classes to import.
    names = {cls.__name__ for cls in type(exc).__mro__}
    status = getattr(exc, "status_code", None)
    if "APITimeoutError" in names:
        return "timeout"
    if "RateLimitError" in names or status == 429:
        return "rate_limited"
    if status is not None and 400 <= status < 500:
        return "bad_request"
    return "transport"


def _usage(
    reported: Any,
    prices: tuple[Decimal, Decimal, Decimal],
    *,
    model: str,
    effort: str,
    latency_ms: int,
    finish_reason: str | None,
) -> LLMUsage:
    def count(source: Any, name: str) -> int:
        return getattr(source, name, None) or 0

    tokens_in = count(reported, "prompt_tokens")
    cached = count(getattr(reported, "prompt_tokens_details", None), "cached_tokens")
    tokens_out = count(reported, "completion_tokens")
    reasoning = count(getattr(reported, "completion_tokens_details", None), "reasoning_tokens")
    price_in, price_cached, price_out = prices
    cost = (tokens_in - cached) * price_in + cached * price_cached + tokens_out * price_out
    return LLMUsage(
        model=model,
        effort=effort,
        tokens_in=tokens_in,
        tokens_in_cached=cached,
        tokens_out=tokens_out,
        tokens_reasoning=reasoning,
        cost_usd=cost / 1_000_000,
        latency_ms=latency_ms,
        finish_reason=finish_reason,
    )


def _read(choice: Any, schema: Mapping[str, Any], usage: LLMUsage) -> tuple[dict[str, Any], str]:
    refusal = getattr(choice.message, "refusal", None)
    if refusal:
        raise StructuredLLMError("refusal", usage=usage, detail=refusal)
    if choice.finish_reason != "stop":
        raise StructuredLLMError(
            "truncated", usage=usage, detail=f"finish_reason={choice.finish_reason}"
        )
    raw = choice.message.content or ""
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise StructuredLLMError("invalid_json", usage=usage, detail=str(exc)) from exc
    if not isinstance(data, dict):
        raise StructuredLLMError("invalid_json", usage=usage, detail="not a JSON object")
    mismatch = _mismatch(data, schema, schema.get("$defs", {}), "$")
    if mismatch:
        raise StructuredLLMError("schema_mismatch", usage=usage, detail=mismatch)
    return data, raw


_JSON_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


def _has_type(value: Any, name: str) -> bool:
    # bool is an int in Python but not in JSON.
    if isinstance(value, bool):
        return name == "boolean"
    return isinstance(value, _JSON_TYPES[name])


def _equals(value: Any, literal: Any) -> bool:
    return value == literal and isinstance(value, bool) == isinstance(literal, bool)


def _mismatch(
    value: Any, schema: Mapping[str, Any], defs: Mapping[str, Any], path: str
) -> str | None:
    """First way ``value`` breaks ``schema``, for the JSON Schema subset this code sends."""
    if "$ref" in schema:
        return _mismatch(value, defs[schema["$ref"].removeprefix("#/$defs/")], defs, path)
    if "anyOf" in schema and all(_mismatch(value, s, defs, path) for s in schema["anyOf"]):
        return f"{path}: matches no anyOf branch"
    if "type" in schema:
        names = [schema["type"]] if isinstance(schema["type"], str) else schema["type"]
        if not any(_has_type(value, name) for name in names):
            return f"{path}: not of type {'/'.join(names)}"
    if "enum" in schema and not any(_equals(value, option) for option in schema["enum"]):
        return f"{path}: not one of the enum values"
    if "const" in schema and not _equals(value, schema["const"]):
        return f"{path}: not the const value"

    children: list[tuple[Any, Mapping[str, Any], str]] = []
    if isinstance(value, dict):
        properties = schema.get("properties", {})
        missing = [key for key in schema.get("required", ()) if key not in value]
        if missing:
            return f"{path}: missing keys {missing}"
        if schema.get("additionalProperties") is False and set(value) - set(properties):
            return f"{path}: unexpected keys {sorted(set(value) - set(properties))}"
        children = [(value[k], sub, f"{path}.{k}") for k, sub in properties.items() if k in value]
    elif isinstance(value, list) and "items" in schema:
        children = [(item, schema["items"], f"{path}[{i}]") for i, item in enumerate(value)]
    found = (_mismatch(item, sub, defs, child) for item, sub, child in children)
    return next((problem for problem in found if problem), None)


def _numbers(usage: LLMUsage) -> str:
    return (
        f"in={usage.tokens_in} cached={usage.tokens_in_cached} out={usage.tokens_out} "
        f"reasoning={usage.tokens_reasoning} cost_usd={usage.cost_usd:f} "
        f"latency_ms={usage.latency_ms} finish={usage.finish_reason}"
    )


def _log_failure(
    purpose: str, model: str, error: StructuredLLMError, cause: BaseException | None
) -> None:
    """Numbers and class names only: a detail or an exception text can quote a body."""
    _LOG.warning(
        "llm_call_failed purpose=%s model=%s kind=%s error=%s status=%s%s",
        purpose,
        model,
        error.kind,
        type(cause).__name__ if cause else "none",
        getattr(cause, "status_code", "none"),
        f" {_numbers(error.usage)}" if error.usage else "",
    )
