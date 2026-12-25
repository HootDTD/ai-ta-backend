---
doc: apollo/stages/script_eval
description: Turns a step-script draft into a stored script, or into every reason it is not usable.
owns:
  - apollo/stages/script_eval.py
related:
  - apollo/stages/_index
  - apollo/stages/script_schema
  - apollo/stages/safe_expr
  - apollo/stages/sympy_eval
  - apollo/stages/script_checks
  - apollo/stages/rounding
last_verified: 2026-12-25
stub: false
---

# apollo/stages/script_eval

## Interface

- `evaluate_script(draft, facts, *, material_doc_ids=()) -> ScriptEvaluation`
  (`stored: StoredScript | None`, `failures`, `usable`). Synchronous, no
  database, no model call; async callers use `asyncio.to_thread`. Authoring
  time only: it imports SymPy.
- `ScriptFailure(kind, where, message)`. All failures are collected for the one
  repair call. What needs a value that failed is skipped, not reported again.

## Failure kinds

- `correctness`: the claimed value disagrees, a reference equation is not
  satisfied, a symbolic `verify` mismatch, or an evaluation that is not one
  finite real number or times out.
- `format`: everything else.

## Invariants & gotchas

- Code is the authority for values: givens from the problem row, constants from
  the script, `step` inputs from this evaluator's own result. Only `material`
  values are the model's; they need a retrieved `doc_id` and a note, and are
  stored `verified=false`.
- Several checks share a step's inputs. A check uses a subset of them plus
  results of earlier checks of the step; the union over the step must equal the
  inputs. A step never lists its own result as an input (inputs are shown
  before the student answers). An idea-only step may list inputs.
- `script_schema.derived_names` feeds both the tolerance and the diagnostics,
  so a result carried inside a step is treated like one carried across steps.
- The claimed value goes through `rounding.accept` and `is_too_coarse`
  (integers exactly); a closed form such as `pi/16` is read as one.
- A plain-identifier `target_unknown` must be `answer.symbol` and come from the
  last non-idea check. A prose target may leave it null. `kind` is that check's
  type, else `conceptual`.
- The answer's expression cannot be literals only.
- `I E N S O Q` are allowed when the givens, target or equations use them.
- `formula.display` joins the step's numeric expressions; a symbolic
  expression is the answer, so it is never displayed there.
- Step texts are searched for the formula's names with
  `practice/formula_names.mentions`, the turn path's own match.
- `leak_check` is `weak` when the value equals an input, an earlier result of
  the step, a literal or a number in the problem text.

## Related

`apollo/stages/_index`, `apollo/stages/script_checks`,
`apollo/stages/sympy_eval`.
