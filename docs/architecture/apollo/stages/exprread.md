---
doc: apollo/stages/exprread
description: The closed-grammar reader for a student's expression in one variable and for closed forms of constants. No eval, no SymPy.
owns:
  - apollo/stages/exprread.py
related:
  - apollo/stages/_index
  - apollo/stages/numparse
  - apollo/stages/rounding
last_verified: 2026-12-24
stub: false
---

# apollo/stages/exprread

## Interface

- `read_expression(text, variable) -> Callable[[float], float] | None`. Reads
  what follows the last `=`, ignores a trailing `+ C`.
- `read_constant(text) -> (Decimal, unit_text) | None`: `pi/16`, `1/ln 2`,
  `sqrt(392.4) m/s`. Call it before the number reader.
- `matches_samples(fn, samples, *, up_to_constant) -> bool | None`: relative
  tolerance 1e-6; `None` under 5 finite points.

Grammar: numbers, the variable, `+ - * / ^ **`, parentheses, `|x|`, `√`,
implicit multiplication, `e`, `pi`, and `sin cos tan sec csc cot arcsin arccos
arctan asin acos atan exp ln log sqrt abs`, with or without parentheses.

## Invariants & gotchas

- It is a reader, not a guesser: leftover text, a second variable or an unknown
  word is `None`. So is `e^2x` (two meanings).
- `log` is the natural log. `sin^-1` is arcsin; other negative powers on a
  function name are `None`.
- A bare argument is one factor plus any following variable or `pi`: `sin 2x`
  is sin(2x), `sin x e^x` is sin(x)·e^x, `sin x/2` is sin(x)/2.
- An implicit factor after a divisor is `None`: `1/2x`, `1/2 ln x`, `1/x(x+1)`
  have two meanings. `(1/2)x`, `1/2*x` and `\frac{1}{2}x` are read.
- A function or constant name is never an unknown unit, so `sqrt(2)/2 pi` is
  `None`.
- `read_constant` needs a function, `pi`, `e` or `√`; plain arithmetic stays
  with the number reader. All that follows the last `=`/`≈` must be the
  expression and at most a unit, so `I got pi/16` is `None` and the number
  reader then sees 16.
- The callable raises only `ValueError` or `ArithmeticError`, and may return
  infinity. Bounds: 600 characters, 300 tokens, nesting 30, exponent 1000.

## Related

`apollo/stages/numparse` (`normalise`, `unit_after`).
