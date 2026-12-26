---
doc: apollo/stages/structured-llm
description: call_structured, the one way new code calls a chat model — pinned per purpose, strict JSON in and checked JSON out, with usage and cost.
owns:
  - apollo/agent/structured_llm.py
related:
  - apollo/stages/_index
  - apollo/conversation/agent/llm-client
  - platform/config-model-pins
last_verified: 2026-12-26
stub: false
---

# apollo/agent/structured_llm

## Interface

- `call_structured(*, purpose, system, payload, schema_name, schema,
  images=(), max_retries=0, client=None) -> StructuredResult`. Synchronous; async callers
  use `asyncio.to_thread`. `images` are image URLs or data URLs.
- `error_label(exc) -> (class name, kind)`, what a log line says of a failure
  anywhere on a model-call path; `kind` is `none` without a `StructuredLLMError`
  in the chain.
- `error_frames(exc) -> str`, where it happened: `file:line function` of each
  frame, causes included; no message, source line or local value.
- `StructuredResult(data, raw, usage)`.
- `LLMUsage(model, effort, tokens_in, tokens_in_cached, tokens_out,
  tokens_reasoning, cost_usd, latency_ms, finish_reason)`.
- `StructuredLLMError(kind, usage, detail)`; `kind` is `timeout`, `transport`,
  `rate_limited`, `bad_request`, `truncated`, `refusal`, `invalid_json` or
  `schema_mismatch`. `detail` is at most 300 characters.

## Data flow

`config.models.STAGE_CALLS[purpose]` is read at call time for model, reasoning
effort, completion cap and timeout. The client is `client`, else
`_llm.bounded_client()` with `max_retries`. One `chat.completions.create` sends
the system text, the payload as a JSON user message and the strict
`json_schema`. With `images` that message is a list instead: the JSON as a text
part, then one `image_url` part per image, in order. The reply is checked for
refusal, `finish_reason`, JSON object and schema, in that order. Cost comes from
`config.models.STAGE_MODEL_PRICES_USD_PER_MTOK`, cached input priced apart.

## Invariants & gotchas

- An unknown purpose or unpriced model raises `ValueError` before a client is
  built.
- Never sends `temperature`: the pinned models reject it.
- `usage` is set on the four failures that had a reply, because those tokens
  were billed. Callers that keep a spend total must add it.
- SDK errors are classified by class name and `status_code`, because the test
  stub of `openai` has no error classes.
- The schema check covers only `type`, `properties`, `required`,
  `additionalProperties: false`, `items`, `enum`, `const`, `anyOf` and `$ref`
  into `#/$defs`. Any other keyword is not enforced here.
- One log line per call with the numbers in the message text (`llm_call`, or
  `llm_call_failed`). Never a prompt, payload, completion or exception text.
  `detail` and the chained exception can quote them, so do not log those.
- `apollo/stages/tests/test_model_pins.py` holds the model ceiling and fails on
  a literal model name or a banned helper in `apollo/stages/`.

## Env flags

None of its own. `bounded_client()` reads its timeout and retry variables; the
per-call timeout and `max_retries` override both.

## Related

`apollo/conversation/agent/llm-client`, `platform/config-model-pins`.
