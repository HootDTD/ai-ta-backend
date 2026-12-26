---
doc: inputs/live-routes
description: POST /live/observe — the one endpoint of Live following; who may call it, its limits, and the single SSE event it answers with.
owns:
  - inputs/live/__init__.py
  - inputs/live/routes.py
  - inputs/live/schema.py
  - inputs/live/limits.py
related:
  - inputs/live-observe
  - inputs/limiter
  - inputs/validation
  - platform/http-server
last_verified: 2026-12-26
stub: false
---

# inputs/live-routes — Live following over HTTP

While a student draws and talks, the browser sends the work so far at each pause.
Nothing is stored: the work is kept only when the student sends it as a
[work turn](work-turn.md).

## Interface

- `create_live_router(require_course_membership)` — `server.py` passes its own check,
  so `inputs` never imports `server`.
- `POST /live/observe` with `ObserveRequest`: `search_space_id`, `seq`, `asked` (the
  student asked for a hint), `impasse` (the browser thinks they are stuck), `work`
  ([work-schema](work-schema.md)) and `recent_reactions`.
- The answer is an event stream of exactly one event. `seq` is the request's own, so the
  browser can drop a late answer.

| Event | Payload |
|---|---|
| `reaction` | `{seq, kind: "acknowledge" \| "hint", text, target: ink id \| null}` |
| `quiet` | `{seq}` |
| `error` | `{seq, code: "observation_failed"}` |

Refusals, in the order they are checked:

| Status | `detail` | When |
|---|---|---|
| 413 | `body_too_large` | over `BODY_BYTES`, 4,000,000 bytes |
| 422 | field and type only | invalid body ([validation](validation.md)) |
| 401 | — | no valid bearer token |
| 403 | `Forbidden for this course` | not a course member (students auto-enroll as on `/ask`) |
| 429 | `rate_limited` | over 60 per student in 10 minutes (`limits.observation_window`) |

## Invariants & gotchas

- The handler and the event generator stay sync `def`: auth, membership and the model
  call all block, and Starlette runs both in its thread pool.
- `CappedBodyRoute` counts bytes as they arrive, so a body without a `Content-Length` is
  capped too. The pinned FastAPI has no body limit of its own.
- The 200 is sent before the model call, so every failure after it must become the
  `error` event. It is logged by class, kind and frames, never with the student's work.
- A browser that leaves does not stop the call. It ends within the timeout of the
  `live_observer` row in `config/models.py`.

## Related

[live-observe](live-observe.md) (what is said), [limiter](limiter.md),
[http-server](../platform/http-server.md).
