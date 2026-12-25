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
- `unconfirmed_inputs(script)` → `(step number, input)` for each
  course-material value nobody has confirmed.

`problem` is the ORM `app.problems` row, not the Pydantic schema.

## Data flow

Both reads take `internal.problem_step_scripts` rows with status `usable` and
keep those whose stored fingerprint equals the problem's current one and that
have no unconfirmed course-material input.
`stages/selection` calls `usable_script_problem_ids`. `script_store` asks
`load_usable_script` before it replaces a script. During a student request,
`practice/turn` and `number_note` call it.

## Invariants & gotchas

- A script is stale, and therefore not usable, once a step, a given value or the
  target changes. Graph annotation does not make it stale.
- An input with `source.kind = "material"` holds a value code cannot check. The
  script is not usable until its `verified` flag is true, which only a person
  sets (`apollo_write_step_scripts confirm-material`). A rewrite starts
  unconfirmed again.
- Changing the canonical form makes every stored script stale; a golden-vector
  test pins it.

## Env flags

None.

## Related

`apollo/persistence/stage-models`, `apollo/persistence/models`.
