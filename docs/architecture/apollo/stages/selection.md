---
doc: apollo/stages/selection
description: Which problem a stage may offer and start - per-stage offers, why a list is empty, and the automatic Teach Apollo pick.
owns:
  - apollo/stages/selection.py
related:
  - apollo/stages/_index
  - apollo/stages/history
  - apollo/stages/scripts
  - apollo/overseer/problem-selector
last_verified: 2026-12-28
stub: false
---

# apollo/stages/selection

## Interface

- `load_stage_pool(db, *, user_id, course_id, concept_id)` → `StagePool`:
  - `offered(stage, difficulty=None)` in pool order.
  - `empty_reason(stage, difficulty)`: `None`, `no_problems`, `no_script`,
    or `generated_practice_only`.
  - `other_difficulties(stage, difficulty)`: the others that offer something.
  - `problems`, `history`.
- `select_for_stage(db, *, user_id, course_id, concept_id, stage,
  problem_code)` for stages 1, 2, 3 and 5.
- `select_teach_problem(db, *, user_id, course_id, concept_id, difficulty,
  attempted_ids=())`: the automatic Teach Apollo pick. `attempted_ids` are this
  session's problem ids, oldest attempt first.
- `held_back_problem_ids(db, *, course_id, concept_id)`: latch on only.

## Data flow

`list_problems_for_concept` (the teachable pool), then the ORM rows of those
ids for the script fingerprints, then the student's history. Session start and
[picker](picker.md) call it. Session start without a named problem and
`handle_next` call `select_teach_problem`, which wraps
`select_problem_personalized`.

## Invariants & gotchas

- Stages 1 to 3 offer problems with a usable, current script, model-written
  ones included. Stages 4 and 5 offer every problem that is not held back,
  whatever the student has practised or attempted.
- Model-written = `solution_source` `generated` and `provenance.writer`
  `apollo_stages`. Only the practice-only setting holds those back from 4 and 5.
- The student picks at stages 1, 2, 3 and 5: no code is `problem_required`,
  before any query. Repeats are allowed and difficulty is not checked.
- Refusals, in order: not in the pool, or held back at 5, is
  `ProblemNotFoundError`; no script at 1 to 3 is `step_script_unavailable`.
- `select_teach_problem`, latch off: one selector call with `attempted_ids`, no
  other query.
- Latch on, course not on: the same call, also skipping held-back ids. Practice
  is not looked at, and a used-up pool is `pool_exhausted`.
- Course on: the selector also skips practised problems. When that leaves
  nothing, the pick is the problem at the difficulty, not held back, that was
  attempted least recently in this session (never attempted first, pool order
  breaks ties), so the current one returns only when it is the only one. With no
  such problem the selector's `pool_exhausted` stands.
- The practice-only setting is protection: it follows the latch, not the course
  list.

## Env flags

`APOLLO_STAGES_TABLES_READY`, `APOLLO_STAGES_COURSE_IDS`,
`APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS`.
