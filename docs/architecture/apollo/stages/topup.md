---
doc: apollo/stages/topup
description: The request for more model-written problems, called where the pool is read.
owns:
  - apollo/stages/topup_hook.py
related:
  - apollo/stages/_index
last_verified: 2026-12-24
stub: false
---

# apollo/stages/topup

## Interface

- `async request_topup(*, course_id, concept_id, difficulty, user_id) -> bool`:
  whether a top-up was queued. A stub that always returns False.

## Invariants & gotchas

- It never raises and never waits on a model, so every caller can await it on a
  student request.
- False whenever authoring is off for the course.

## Env flags

None read yet.
