---
doc: apollo/stages/script_checks
description: Authoring-time checks on a step script - the residual check against the reference equations, and the precomputed wrong answers.
owns:
  - apollo/stages/residual.py
  - apollo/stages/diagnostics.py
related:
  - apollo/stages/_index
  - apollo/stages/safe_expr
  - apollo/stages/sympy_eval
  - apollo/stages/script_schema
last_verified: 2026-12-24
stub: false
---

# apollo/stages/script_checks

## Interface

- `residual.check_residuals(facts, values, *, rounded_integer_symbols)
  -> ResidualReport(checked, not_checkable, mismatches)`. `values` are SymPy
  numbers for the givens, constants and script results; `mismatches` pairs a
  reference step id with what was left over.
- `diagnostics.build_diagnostics(checked, *, expected, unit, inputs,
  input_units, derived_names, earlier_values) -> list[Diagnostic]`.

## Invariants & gotchas

- **Residual** replaces solving the system: values are substituted into each
  `equation` step that is not `display`, after `safe_expr.check_equation`, and
  parsed by `apollo.solver.sympy_exec.parse_zero_form` in a killable child
  (5 s). Stored equations are model-written for authored problems.
- A `simplification` step's `substitution` pairs are aliases in both
  directions; when neither side has a value they share one symbol.
- Zero is relative: 1e-6 of the largest term, with no absolute floor.
- Not checkable (neither pass nor fail): refused or unparseable text, a symbol
  without a value, a non-real result, or a symbol in `rounded_integer_symbols`
  (an n rounded up from a bound does not satisfy the bound exactly).
- **Diagnostics** import no SymPy. Order, which the 40-entry cap follows: sign,
  swapped same-unit inputs, dropped square or 1/2, an input replaced by another
  result, powers of ten, percent against fraction (only for `%`, which then
  takes the place of the factor-100 powers), a derived value rounded to two
  figures, another step's value. A step with many inputs can reach the cap
  before the later categories.
- Calculus expressions get only the entries made from the result itself.
- An `other_step` entry's `part` is that step's symbol; `numeric_verdict`
  reports it as `matched_symbol`.

## Related

`apollo/stages/_index`, `apollo/stages/sympy_eval`,
`apollo/stages/script_schema` (`derived_names`).
