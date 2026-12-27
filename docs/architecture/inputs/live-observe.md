---
doc: inputs/live-observe
description: The model call of Live following — what it is shown of the last minute, when a hint is allowed, and what it must never say.
owns:
  - inputs/live/observe.py
  - inputs/live/prompts.py
related:
  - inputs/live-routes
  - inputs/work-fuse
  - inputs/work-prompts
  - apollo/stages/structured-llm
  - platform/config-model-pins
last_verified: 2026-12-26
stub: false
---

# inputs/live-observe — what Hoot says while the student works

## Interface

`observe(request: ObserveRequest) -> Observation` — one blocking
`call_structured(purpose="live_observer")` without retries, since a late reaction is
worthless. `Observation` is `action` (`quiet`, `acknowledge`, `hint`), `text` and `target`.
Also run live by `scripts/check_input_models.py`.

## What the model is shown

- `situation`: `asked`, else `stuck` when `impasse`, else `pause`.
- `timeline`: [`fuse`](work-fuse.md) over the last 60 seconds, counted back from the
  latest speech or ink, not from the time of the request.
- `ink`: the items of that minute still on the board, with their ids.
- `already_told`: the reactions the browser says it showed.
- The image of the **whole** board, when there is a sketch.

## Rules

- **A hint needs an impasse or a question.** At a plain pause a hint becomes `quiet`
  here in code, whatever the model answered.
- **A question is never met with silence**: with `asked` the schema has no `quiet`, so
  such a reply fails the call.
- A `target` that is erased, older than the minute or unknown becomes null.
- **`LIVE_PROMPT` forbids course facts, solutions and citations.** Live does no retrieval,
  so it has no source for any of them; those belong to the answer of the sent turn. This
  also replaces the scope check: Live speaks only about the student's own work.
- Student text is sent as JSON, so it cannot imitate another part of the message.

## Related

[live-routes](live-routes.md), [structured-llm](../apollo/stages/structured-llm.md),
[config-model-pins](../platform/config-model-pins.md).
