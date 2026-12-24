---
doc: apollo/stages/topup
description: The request for more model-written problems, called where the pool is read and after a graded submit.
owns:
  - apollo/stages/topup_hook.py
  - apollo/stages/authoring/topup.py
related:
  - apollo/stages/_index
  - apollo/stages/authoring/queue
last_verified: 2026-12-24
stub: false
---

# apollo/stages/topup

## Interface

- `async request_topup(*, course_id, concept_id, difficulty, user_id) -> bool`:
  whether a top-up was queued. The seam every caller uses.
- `async schedule_topup(..., session_factory=get_async_session) -> bool`: the
  work behind it (`authoring/topup.py`).
- Called by the done route after a stage 4 or 5 submit and once per picker open,
  on a course that is on. Both callers also catch and log what it raises.

## Invariants & gotchas

- It never raises and never waits on a model, so every caller can await it on a
  student request. It is bounded to 3 seconds.
- False, with no query, whenever authoring is off for the course.
- False when the concept is not the course's: callers pass the request's
  `concept_id` unchecked.
- Unseen = tier-2, unquarantined problems with no attempt by this student at any
  stage. Under two at a difficulty queues the missing slots; with no difficulty,
  each one the concept has teachable problems at.
- True also when the job was already open.
- It runs on its own owner session (`app_runtime` has no grant on the queue).

## Env flags

`APOLLO_STAGES_AUTHORING_COURSE_IDS` (with the stages latch and course list).
