---
doc: apollo/stages/sympy_eval
description: Authoring-time SymPy over validated script expressions - exact values in a killable child for calculus, the rounding tolerance, and symbolic checks.
owns:
  - apollo/stages/sympy_eval.py
related:
  - apollo/stages/_index
  - apollo/stages/safe_expr
  - apollo/stages/rounding
last_verified: 2026-12-24
stub: false
---

# apollo/stages/sympy_eval

## Interface

Expressions come in only as `safe_expr.CheckedExpression`; values are SymPy
numbers. Every failure is an `ExpressionError` with a readable reason.

- `exact(value) -> Rational`: the decimal as written.
- `to_decimal(value, digits=30) -> Decimal`; `exact_text(value) -> str` (the
  30-digit decimal when the exact form is over 200 characters or too long for
  Python to print).
- `to_number(value)` (Fraction or Decimal for `safe_expr`),
  `is_finite_real(value)`, `in_child(job, arguments, deadline_s)`: the killable
  child, also used by `residual`.
- `to_sympy(checked, symbols)`: builds from the validated AST.
- `evaluate(checked, values, *, deadline_s=5.0)`: one finite real number.
- `rounding_tolerance(checked, values, derived_names) -> Decimal`: rule 10.
  Sum over the derived inputs of slope times half a unit in the 3rd figure; the
  largest change over that half unit where there is no usable derivative
  (`floor ceiling Abs Min Max`, calculus, a non-finite slope).
- `sample_points(lo, hi)`: 7 interior points.
- `verify_symbolic(checked, of, *, kind, variable, values, domain)`: the
  expression (`equals`) or its derivative (`derivative_equals`) matches `of` to
  1e-9 relative at all 7 points; returns `(point, value)` of the expression.

## Invariants & gotchas

- **No request handler may import this module**; the turn path never imports
  SymPy.
- No `parse_expr`, `sympify` or `eval`.
- Arithmetic runs inline, after `safe_expr.evaluate_exact` has accepted it:
  SymPy hangs on `floor(exp(exp(100)))`, the Decimal pass overflows instead.
- Calculus and symbolic checks run in a child (fork, else spawn with 20 s for
  the import) killed at the deadline. An unevaluated `Integral`, `Limit`, `Sum`
  or `Derivative` is a failure, never numeric quadrature.
- `limit` is SymPy's default: the limit from the right.
- `pi` outside a trig argument counts as rounded to 3 figures; inside one it is
  exact, because the allowance there would accept a wrong value of g.

## Related

`apollo/stages/_index`, `apollo/stages/safe_expr`, `apollo/stages/rounding`.
