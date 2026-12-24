---
doc: apollo/stages/guards
description: What a route knows about its session's stage, the refusals it makes from that, and the stored-grade replay.
owns:
  - apollo/stages/guards.py
  - apollo/stages/replay.py
related:
  - apollo/stages/_index
  - apollo/stages/errors
  - apollo/conversation/routing/router
  - apollo/conversation/handlers/done
last_verified: 2026-12-24
stub: false
---

# apollo/stages/guards

## Interface

- `StageContext` (frozen): `stage` (4 when the current attempt has no stage row),
  `attempt_id`, `problem_id`, `attempt_result`, `session_status`,
  `problem_withdrawn`, `practised_elsewhere`, `course_id`, `concept_id`,
  `difficulty`.
- `load_stage_context(db, *, session_id)`: one statement, columns only.
- `guard_teach_route(db, *, session_id, check_practised, check_withdrawn)`:
  Teach Apollo routes. `None`, without a query, while the latch is off. A stage
  row is `wrong_stage_route`; then the two checks asked for.
- `require_stage_session(db, *, session_id, stages, write)`: stage routes.
  `stages_not_enabled` while the latch is off, then the stage, then for a write
  `session_closed` and `problem_withdrawn`. Ownership and membership stay with
  `require_session_owner`.
- `refuse(error, *, session_id, stage)` logs and raises;
  `refuse_graded_work(ctx, ...)` is the practised and withdrawn checks.
- `replay.replay_stored_grade(db, *, session_id, attempt_id)`: the stored Done
  payload of a graded attempt, or `problem_withdrawn` when none is stored.
  Writes nothing.

## Data flow

`apollo/api.py` calls the guards before the handler (table in
[routing/router](../conversation/routing/router.md)). Done uses the context
directly to dispatch.

## Invariants & gotchas

- "Current attempt" is the newest attempt on the session's current problem, as
  in the chat, done, retry, next and restart handlers.
- "Practised" is another attempt by the same student on that problem, at stage
  1 to 3, with `opened_at` set.
- Columns, never ORM entities: a handler's later row lock must not find a stale
  object in the identity map.
- The guard and the handler read separately, so a practice opening that lands
  between them passes that one request.
- The replay exists because `handle_done` looks the problem up in the teachable
  pool first and raises for a pulled one.

## Env flags

`APOLLO_STAGES_TABLES_READY`. The course list is not read here.
