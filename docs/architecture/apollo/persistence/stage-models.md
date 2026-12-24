---
doc: apollo/persistence/stage-models
description: ORM models for the three Apollo stage tables — stage attempts, step scripts, and the problem authoring job queue.
owns:
  - apollo/persistence/stage_models.py
related:
  - apollo/persistence/_index
  - apollo/persistence/models
  - apollo/stages/model
  - database/supabase-migrations
last_verified: 2026-12-23
stub: false
---

# apollo/persistence/stage-models

## Interface

| Model | Table | Holds |
|---|---|---|
| `StageAttempt` | `app.stage_attempts` | 1:1 with a `ProblemAttempt` started at stage 1, 2, 3 or 5: stage, per-step `practice_state`, turn fence, completion, XP, Exam `report` |
| `ProblemStepScript` | `internal.problem_step_scripts` | one script per problem; `status` usable or unusable; `script_sha`, `solution_fingerprint` |
| `ProblemAuthoringJob` | `internal.problem_authoring_jobs` | authoring queue, spend ledger and discard log |

## Data flow

Migration `20261223120000_apollo_stages` is the schema authority.
`apollo/persistence/models.py` imports this module at its end, so importing
either one registers all three tables on `Base.metadata`.

## Invariants & gotchas

- **Never assign to a loaded `StageAttempt`.** Write with a Core
  `update(StageAttempt)...execution_options(synchronize_session=False)` judged by
  `rowcount`, with `datetime.now(UTC)` timestamps. An attribute write makes the
  session emit a second, unguarded UPDATE.
- **Column-level UPDATE grant.** `app_runtime` cannot update `attempt_id`,
  `course_id`, `user_id`, `problem_id`, `started_stage` or `created_at`.
- **`report` uses `none_as_null`**: JSON `null` fails its CHECK.
- **Enqueue with a target-less `on_conflict_do_nothing()`** (no
  `index_elements`). A target with bind parameters stops matching the partial
  unique index after five executions on a connection.
- **Deploy order.** The tables may be absent where the migration has not been
  applied, so no existing query may join or load them unconditionally.
- No `relationship()` or backref to existing models, and no ORM FK on `user_id`.

## Env flags

None.

## Related

`apollo/persistence/models`, `apollo/stages/model`,
`database/supabase-migrations`.
