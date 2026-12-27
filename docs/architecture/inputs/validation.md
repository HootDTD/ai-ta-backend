---
doc: inputs/validation
description: The 422 body of the routes that carry student work, which names the bad field but never repeats its value.
owns:
  - inputs/validation.py
related:
  - inputs/work-schema
  - inputs/speech
  - inputs/live-routes
  - platform/http-server
last_verified: 2026-12-27
stub: false
---

# inputs/validation — 422 without the rejected input

FastAPI's default 422 repeats the rejected value, which here can be a whole sketch or
transcript.

## Interface

- `validation_error_response(request, error)` — registered in `server.py` for
  `RequestValidationError`. On `STUDENT_WORK_PATHS` it answers
  FastAPI's default body without each error's `input`; every other route is unchanged.
- `STUDENT_WORK_PATHS` — `/ask/stream`, `/speech/token`, `/live/observe` and `/work/read`. Paths are
  compared exactly. **A new route that takes student work must be added here.**

## Related

[work-schema](work-schema.md) (the error types), [http-server](../platform/http-server.md).
