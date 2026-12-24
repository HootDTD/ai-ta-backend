---
doc: apollo/stages/numparse
description: Reading a student's numbers and units — a fixed tokenizer and one code-owned unit table, with no evaluation and no model.
owns:
  - apollo/stages/numparse.py
  - apollo/stages/units.py
related:
  - apollo/stages/_index
  - apollo/stages/scripts
last_verified: 2026-12-24
stub: false
---

# apollo/stages/numparse and units

## Interface

- `find_numbers(text) -> tuple[NumberReading, ...]`: every number, in order.
- `select_answer(text, symbol) -> (NumberReading | None, all)`: the number to
  judge. In order: after the last `=`/`≈` of the clause starting at the last
  `<symbol> =`; after the last `=`/`≈`; the only number; the last number.
- `prepare(text)`: the text `start`/`end` index (normalised, `(1)/(2)` as `1/2`).
- `normalise(text, *, fraction)`: unicode spaces, minus signs, super and
  subscripts, and the LaTeX subset students type. `fraction` is what `\frac`
  becomes.
- `unit_after(tail, currency) -> (text, Unit | None, unknown, used)`: the unit
  at the start of `tail`; `exprread` uses it to recognise unknown units.
- `parse_unit(text) -> Unit | None`, `conversion_factor(from_unit, to_unit)`,
  `KNOWN_UNIT_TEXTS` (the units a step script may name), `NO_DIMS`,
  `CURRENCY_DIMS`.

`NumberReading(readings, raw, start, end, exact, percent, unit, unit_text,
unit_unknown)`. `readings` holds `(value, quantum)` pairs, most likely first.

## Invariants & gotchas

- Student text is never evaluated, and no float is used.
- A value is as written. Scale words, currency and percent live in `unit`:
  `$10.7 trillion` is 10.7 with a currency unit of scale 10^12.
- `quantum` is the place value of the last written digit. An integer with
  trailing zeros gives one reading per possible quantum; 0 marks an exact
  integer fraction. Space-grouped digits also give the readings without the
  leading groups (`section 2 162 555 Pa`).
- A comma followed by three digits is a thousands separator, never a decimal
  comma.
- Only the first 8000 characters are read. A caller scanning longer text must
  split it. Numbers over 49 digits are dropped.
- `start` and `end` index `prepare(text)`, not the input.
- Closed forms (`pi/16`, `sqrt(392.4)`) are not read here; their digits come
  out as plain numbers. `exprread.read_constant` reads them and runs first.
- `unit_unknown` means something unit-like follows that the table cannot read
  (`ft/s`, `psi`, `$5m`). Callers must not treat it as a missing unit.
- Unit symbols are case-sensitive (`Pa`, not `pa`); unit words are not.
  Everything after a `/` is in the denominator.
- `ms` to a negative power (`ms^-1`) is unreadable: it is written for m/s as
  often as for per millisecond. `/ms` is read.
- A `)` belongs to a unit only when the unit opened it (`(4 m/s)`).
- In the symbol's clause, a parenthesis holding `=` ends the clause:
  `v2 = 4 m/s (twice v1 = 2 m/s)` answers 4.
- `deg` and `rad` are both dimensionless with scale 1, so no conversion between
  them happens.
- `units.parse_unit` imports `numparse.normalise` inside the function to break
  the import cycle.

## Related

`apollo/stages/_index`, `apollo/stages/scripts`.
