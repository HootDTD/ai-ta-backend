---
doc: apollo/stages/guards
description: The facts about a session's stage that a route decides on.
owns:
  - apollo/stages/guards.py
related:
  - apollo/stages/_index
  - apollo/stages/errors
last_verified: 2026-12-24
stub: false
---

# apollo/stages/guards

## Interface

- `StageContext` (frozen): `stage` (4 when the current attempt has no stage row),
  `attempt_id`, `problem_id`, `attempt_result`, `session_status`,
  `problem_withdrawn`, `practised_elsewhere`, `course_id`, `concept_id`,
  `difficulty`.

## Data flow

Passed to `apollo.stages.exam.submit.handle_exam_done`. Nothing builds it and no
route is guarded yet.

## Env flags

None.
