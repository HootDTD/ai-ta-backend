---
doc: apollo/stages/history
description: A student's stage history in one course - finished, started and practised problems, grades per graded stage, the resumable session.
owns:
  - apollo/stages/history.py
related:
  - apollo/stages/_index
  - apollo/stages/recommendation
  - apollo/persistence/stage-models
  - apollo/persistence/models
last_verified: 2026-12-28
stub: false
---

# apollo/stages/history

## Interface

- `load_stage_history(db, *, user_id, course_id)` → `StageHistory`, one query.
  - `problems[database id]` → `ProblemHistory`: `finished`, `started` (begun and
    never finished at that stage), `practised`, `grades[stage]`,
    `sessions[stage]`.
  - `latest_finished[concept id]` → `FinishedAttempt` (defined in
    [recommendation](recommendation.md)); `finished_by_concept[concept id]`.
  - `resumable` → `ResumableSession` or `None`.
- `practised_problem_ids(db, *, user_id, course_id)`: one query on
  `app.stage_attempts` only.
- `fold_history(rows)`: the pure fold of `HistoryRow`s, in ascending attempt id.

## Data flow

`app.problem_attempts` left joined to the stage row, the problem and the
session. Read by `selection`: the history for the stage pool,
`practised_problem_ids` for the automatic Teach Apollo pick.

## Invariants & gotchas

- An attempt without a stage row is stage 4.
- Finished: `practice_completed_at` at stages 1 to 3; `result = 'graded'` at
  4 and 5.
- `grades` has stages 4 and 5 only, with browse's rule: highest score, latest
  wins ties, feedback from that attempt. A report with no readable grade still
  finishes its stage.
- `sessions` has the session of the latest finished attempt at stages 1, 2, 3
  and 5 whose problem is still that session's current one, so it reopens as that
  recap or report. Never stage 4: its snapshot has no report. The stage is the
  one the row finished at, which a drop-down lowers.
- "Latest" is the highest attempt id: attempts have no graded-at time.
- Pulled problems keep their marks but are never resumable.
- Resumable: the active session's newest attempt on its current problem has a
  stage row, is not finished and is not graded.

## Env flags

None. Callers gate on the latch: the stage table must exist.
