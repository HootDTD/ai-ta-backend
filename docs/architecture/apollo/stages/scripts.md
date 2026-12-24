---
doc: apollo/stages/scripts
description: Solution fingerprint for staleness, and the reads that return only usable step scripts.
owns:
  - apollo/stages/scripts.py
related:
  - apollo/stages/_index
  - apollo/persistence/stage-models
  - apollo/persistence/models
last_verified: 2026-12-24
stub: false
---

# apollo/stages/scripts

## Interface

- `solution_fingerprint(problem)` → sha256 hex of the canonical JSON (sorted
  keys, no spaces) of the reference steps without `entity_key` and
  `declared_paths`, `given_values` and `target_unknown`.
- `load_usable_script(db, problem)` → the `ProblemStepScript` row, or `None`.
- `usable_script_problem_ids(db, problems)` → set of problem database ids, with
  one query.

`problem` is the ORM `app.problems` row, not the Pydantic schema.

## Data flow

Both reads take `internal.problem_step_scripts` rows with status `usable` and
keep those whose stored fingerprint equals the problem's current one.
`stages/selection` calls `usable_script_problem_ids`. `script_store` asks
`load_usable_script` before it replaces a script; no request handler calls
`load_usable_script` yet.

## Invariants & gotchas

- A script is stale, and therefore not usable, once a step, a given value or the
  target changes. Graph annotation does not make it stale.
- Changing the canonical form makes every stored script stale; a golden-vector
  test pins it.

## Env flags

None.

## Related

`apollo/persistence/stage-models`, `apollo/persistence/models`.
