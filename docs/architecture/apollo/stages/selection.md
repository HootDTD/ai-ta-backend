---
doc: apollo/stages/selection
description: Which problem a stage may offer and start - per-stage offers, why a list is empty, and what Teach Apollo must skip.
owns:
  - apollo/stages/selection.py
related:
  - apollo/stages/_index
  - apollo/stages/history
  - apollo/stages/scripts
  - apollo/overseer/problem-selector
last_verified: 2026-12-24
stub: false
---

# apollo/stages/selection

## Interface

- `load_stage_pool(db, *, user_id, course_id, concept_id)` → `StagePool`:
  - `offered(stage, difficulty=None)` in pool order.
  - `empty_reason(stage, difficulty)`: `None`, `no_problems`, `no_script`,
    `all_practiced` or `generated_practice_only`.
  - `other_difficulties(stage, difficulty)`: the others that offer something.
  - `problems`, `history`.
- `select_for_stage(db, *, user_id, course_id, concept_id, stage,
  problem_code)` for stages 1, 2, 3 and 5.
- `teach_exclusions(db, *, user_id, course_id, concept_id)`: database ids a
  Teach Apollo start must skip.
- `held_back_problem_ids(db, *, course_id, concept_id)`: latch on only.

## Data flow

`list_problems_for_concept` (the teachable pool), then the ORM rows of those
ids for the script fingerprints, then the student's history. Session start,
`handle_next` and [picker](picker.md) call it.

## Invariants & gotchas

- Stages 1 to 3 offer problems with a usable, current script, model-written
  ones included. Stages 4 and 5 offer problems the student has not practised.
- Model-written = `solution_source` `generated` and `provenance.writer`
  `apollo_stages`. Only the practice-only setting holds those back from 4 and 5.
- The student picks at stages 1, 2, 3 and 5: no code is `problem_required`,
  before any query. Repeats are allowed and difficulty is not checked.
- Refusals, in order: not in the pool, or held back at 5, is
  `ProblemNotFoundError`; practised at 5 is `problem_already_practiced`; no
  script at 1 to 3 is `step_script_unavailable`.
- `teach_exclusions` is protection: it follows the latch, not the course list,
  and runs no query while the latch is off.

## Env flags

`APOLLO_STAGES_TABLES_READY`,
`APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS`.
