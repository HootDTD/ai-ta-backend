---
doc: inputs/work-routes
description: POST /work/read — a sketch read into typed text for the screens that take typed answers (Apollo's levels); who may call it, its limits and its refusals.
owns:
  - inputs/work/routes.py
related:
  - inputs/work-reading
  - inputs/work-prompts
  - inputs/work-schema
  - inputs/limiter
  - inputs/validation
  - platform/http-server
last_verified: 2026-12-27
stub: false
---

# inputs/work-routes — a sketch as typed text

Apollo's levels take a typed message and check it as one. So a sketch is not sent to a
level: the browser has it read here, puts the reading into the text box, and the
student checks it and sends it as their own message. The levels' routes, checks and
storage are unchanged, and **this route stores nothing**.

## Interface

- `create_work_router(require_course_membership)` — `server.py` passes its own check,
  so `inputs` never imports `server`.
- `POST /work/read` with `ReadRequest`: `search_space_id` and `work`
  ([work-schema](work-schema.md)). The work must have a sketch.
- 200: `Reading.interpretation()` — `summary`, `lines` (`text`, `confidence`),
  `diagram`, `conflicts` — with `Cache-Control: no-store`.
- The call is `read_work` with `TYPED_READING_PROMPT` and no photos
  ([work-reading](work-reading.md), [work-prompts](work-prompts.md)).

Refusals, in the order they are checked:

| Status | `detail` | When |
|---|---|---|
| 413 | `body_too_large` | over `inputs.live.limits.BODY_BYTES` |
| 422 | field and type only | invalid body, or `sketch_required` ([validation](validation.md)) |
| 401 | — | no valid bearer token |
| 403 | `Forbidden for this course` | not a course member (students auto-enroll as on `/ask`) |
| 429 | `rate_limited` | over 30 per student in 10 minutes (`limits.read_window`) |
| 422 | `sketch_unreadable` | the model answered `readable: false` |
| 502 | `reading_failed` | the reading call itself failed |

## Invariants & gotchas

- The handler is `async`: the membership check blocks, so it runs in the thread pool,
  and `read_work` puts the model call in a thread of its own.
- A failed call and an unreadable sketch are different answers. The student is told to
  try again after the first and to write more clearly after the second.
- The limit is per web process ([limiter](limiter.md)), like the speech and Live ones.
- A failure is logged by class, kind and frames, never with the work.

## Related

[work-reading](work-reading.md), [work-schema](work-schema.md),
[http-server](../platform/http-server.md).
