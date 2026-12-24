---
doc: apollo/stages/topup
description: The request for more model-written problems, called where the pool is read and after a graded submit.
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
- Called by the done route after a stage 4 or 5 submit and once per picker open,
  on a course that is on. Both callers also catch and log what it raises.

## Invariants & gotchas

- It never raises and never waits on a model, so every caller can await it on a
  student request.
- False whenever authoring is off for the course.

## Env flags

None read yet.
