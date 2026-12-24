---
doc: apollo/stages/rounding
description: Rule 10 — whether a written number is the expected value rounded, too coarse to credit, and how Hoot writes a value. Decimal only.
owns:
  - apollo/stages/rounding.py
related:
  - apollo/stages/_index
  - apollo/stages/numparse
  - apollo/stages/exprread
last_verified: 2026-12-24
stub: false
---

# apollo/stages/rounding

## Interface

- `accept(expected, written, quantum, tol) -> bool`. With `d` the difference in
  magnitude, `-(tol + quantum) < d <= tol + quantum/2`: rounded or truncated at
  the writer's own precision. `quantum == 0` (exact fraction, closed form):
  `|written - expected| <= tol + 1e-9*|expected|`.
- `is_too_coarse(expected, written, quantum)`.
- `needed_sig_figs(x, cap=6)`, `written_sig_figs(value, quantum)` (99 when
  exact), `half_unit(x, sig)` (0 when `sig` figures hold `x` exactly).
- `format_value(x, sig=6) -> str`: the text Hoot shows.
- `CARRY_SIG_FIGS = 3` (owner decision).

## Invariants & gotchas

- The script writer's claimed value, the cold solve and the student all go
  through `accept`.
- `accept` alone takes `1` for 0.5, because 1 is 0.5 rounded to units. Callers
  must also ask `is_too_coarse`: fewer than min(3, figures needed), or a value
  of at most 3 figures with one of them rounded away.
- Decimal at precision 50, inside `localcontext`; the process context is not
  changed.

## Related

`apollo/stages/numparse` supplies `(value, quantum)`.
