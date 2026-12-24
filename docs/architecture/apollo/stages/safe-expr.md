---
doc: apollo/stages/safe_expr
description: The AST allowlist every model-written expression passes, the SymPy-free evaluator and perturbations over it, and the worked-line printer.
owns:
  - apollo/stages/safe_expr.py
  - apollo/stages/worked_line.py
related:
  - apollo/stages/_index
  - apollo/stages/exprread
last_verified: 2026-12-24
stub: false
---

# apollo/stages/safe_expr

## Interface

- `symbol_name_problem(name, *, problem_names) -> str | None`.
- `check_expression(source, *, names, bound) -> CheckedExpression`: the only way
  a script expression enters the number code. Raises `ExpressionError`.
- `check_equation(symbolic) -> (names, "lhs - (rhs)")`: the same walk for a
  stored reference equation; the text is rebuilt from the tree and may then go
  to `apollo.solver.sympy_exec.parse_zero_form`.
- `evaluate_exact(checked, values) -> Fraction | Decimal`: no SymPy. Fractions
  while exact, 50-digit Decimals for roots, `exp`, `log`, non-integer powers and
  `pi`; `math` for trig.
- `guard_exponents(checked, values)`: call before any evaluator, SymPy included.
- `guard_equation_exponents(text, values)`: the same for the text of a stored
  equation; an exponent holding a symbol without a value is left alone.
- `as_decimal(value) -> Decimal`.
- `perturbations(checked)`: yields `(part, CheckedExpression)` with one square or
  one factor of 1/2 dropped.
- `worked_line.check_latex_name(text) -> str | None`: the problem with a
  model-written LaTeX name, or `None`.
- `worked_line.render_latex(checked, latex_names) -> str`: the symbolic line.
- `worked_line.worked_line(checked, *, symbol_latex, latex_names, values,
  value_text, unit) -> str`: `symbol = symbolic = substituted = value unit` as
  bare LaTeX (no delimiters), repeated parts dropped.

Allowed: `+ - * / **` (`^` reads as `**`), unary sign, numbers, declared names,
`pi`, `sqrt exp log ln sin cos tan asin acos atan Abs floor ceiling` (one
argument), `Min Max` (two). With `bound` variables also `limit(f, x, a)`,
`diff(f, x)`, `integrate(f, x | (x, a, b))`, `Sum(f, (x, a, b))` and, inside
them only, `oo` and the bound names. `Rational(int, int)` in stored equations
only.

## Invariants & gotchas

- Text is only ever given to `ast.parse`; no `eval`, `exec` or `compile`.
- The module must not import SymPy: the turn path imports it.
- Guards: 400 characters, 150 nodes, literals 1e15, no power inside an
  exponent, exponents 64 when written as literals and 2000 once values are in.
  Both limits apply to the product along powers of powers (`(a**64)**64`).
- Intermediate results are capped (100,000 bits, Decimal exponent 40,000) so a
  short expression cannot run for seconds.
- In a stored equation every exponent without a symbol is computed, calls and
  `Rational` included (`10**sqrt(10**14)` is refused). Other SymPy hangs
  (`floor(exp(exp(100)))`) pass the walk; parse stored equations in a child.
- Exponents that depend on a bound variable or a calculus call are not guarded
  here; the calculus evaluator must run in a killable child.
- The letters `I E N S O Q` are symbols only when the problem uses them, so
  every declared name needs its own explicit SymPy `Symbol`.
- `check_equation` keeps the first equality of a chain. Prose identities
  (`integral u dv = ...`) raise; callers count them as not checkable.

## Worked lines

- Printed from the validated tree in written order, never by SymPy, which
  re-sorts terms.
- Every declared name needs an entry in `latex_names`; bound variables default
  to the name and are never substituted.
- Names: letters, digits, `_ ^ { } ( ) , '`, space and the commands in
  `_NAME_COMMANDS`, balanced braces, at most 40 characters. A refused name or
  unit, or a missing value, raises `ExpressionError`.
- Substituted values use `rounding.format_value` (6 figures); literals keep the
  digits the script wrote.

## Related

`apollo/stages/_index`, `apollo/stages/exprread` (student text, which never
comes here).
