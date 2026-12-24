---
doc: apollo/stages/model
description: Stage numbers, stage groups, the Python mirrors of the stage tables' CHECK enums, and which stages this build serves.
owns:
  - apollo/stages/__init__.py
  - apollo/stages/model.py
  - apollo/stages/practice/__init__.py
  - apollo/stages/exam/__init__.py
related:
  - apollo/stages/_index
  - apollo/persistence/stage-models
  - database/supabase-migrations
last_verified: 2026-12-23
stub: false
---

# apollo/stages/model

## Interface

- `WALKTHROUGH, GUIDED, COACHED, TEACH_APOLLO, EXAM` = 1..5, the wire `stage`.
- `PRACTICE_STAGES` (1,2,3), `GRADED_STAGES` (4,5), `ROW_STAGES` (1,2,3,5).
- `SCRIPT_STATUSES`, `DIFFICULTIES`, `JOB_KINDS`, `JOB_STATES`. `DIFFICULTIES`
  is derived from `apollo.schemas.problem.Difficulty`.
- `implemented_stages()` → stage 4 plus `practice.SERVED_STAGES` plus
  `exam.SERVED_STAGES`, sorted. Both are empty today.

## Data flow

`practice/` and `exam/` each declare their own `SERVED_STAGES`, so the two
modules enable their stages without editing a shared line.
`implemented_stages()` reads both at call time.

## Invariants & gotchas

- Every tuple that mirrors a SQL CHECK is compared with the migration text by
  `apollo/stages/tests/test_model_sql_drift.py`.
- In backend identifiers "ladder" already means the wrongness ladder; do not use
  it for stages.

## Env flags

None.

## Related

`apollo/persistence/stage-models`, `database/supabase-migrations`.
