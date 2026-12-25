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
- `select_with_certainty(text, symbol)`: the same, plus whether the choice is
  more than a guess: the only number; the one number of the symbol's clause; or
  the last number, after an `=` with no name in front of it.
- `spelled(symbol)`: the pattern for a symbol as typed (`v_2` = `v2`). The one
  spelling rule for `select_answer`, the practice engine and the leak checks.
- `prepare(text)`: the text `start`/`end` index (normalised, `(1)/(2)` as `1/2`).
- `normalise(text, *, fraction)`: unicode spaces, minus signs, super and
  subscripts, and the LaTeX subset students type. `fraction` is what `\frac`
  becomes.
- `unit_after(tail, currency) -> (text, Unit | None, unknown, used)`: the unit
  at the start of `tail`; `exprread` uses it to recognise unknown units.
- `unit_stops(rest)`: nothing after a unit could still belong to it.
- `join_unit_words(text)` (same length), `is_unit_word`, `UNIT_CONNECTORS`.
- `parse_unit(text) -> Unit | None`, `conversion_factor(from_unit, to_unit)`,
  `scales_of(dims)` (every table scale of a dimension),
  `KNOWN_UNIT_TEXTS` (the units a step script may name), `NO_DIMS`,
  `CURRENCY_DIMS`.

`NumberReading(readings, raw, start, end, exact, percent, unit, unit_text,
unit_unknown, unit_open)`. `unit_open`: the message goes on after the unit
(anything but the end, punctuation, a bracket or `=`); for a plain currency
(`$`, `dollars`, `USD`) any later word, bracketed or not. `readings` holds `(value, quantum)` pairs, most likely first.

## Invariants & gotchas

- Student text is never evaluated, and no float is used.
- A value is as written. Scale words, currency and percent live in `unit`:
  `$10.7 trillion` is 10.7 with a currency unit of scale 10^12.
- `quantum` is the place value of the last written digit. An integer with
  trailing zeros gives one reading per possible quantum; 0 marks an exact
  integer fraction. Space-grouped digits also give the readings without the
  leading groups (`section 2 162 555 Pa`).
- A comma followed by three digits is read as a thousands separator, except
  after a lone 0 (`0,697` is a decimal). `numeric_verdict` asks again when the
  decimal reading of `1,500` would not be a miss.
- Rule for misses (stated in `numeric_verdict._only_if_understood`): the reader
  must say when it has not read all of a unit. A unit or scale it does not see
  at all (`in kPa: 194`, `194 kilo pascals`) is caught there by the scale-match
  gate (`apollo/stages/rounding`), not by more words here. `.`, `·` or `-` between unit
  words, `per`, `square`, `cubic`, `squared`, `cubed` and signed exponents are
  read. Any other unit-like text after a unit (`m.p.s`, `meters a second`,
  `m s -1`, `m persecond`) makes the whole run `unit_unknown`, so none of its
  digits is a second number. "Unit-like": a table word, a foreign unit, a
  connector, or a word of 3 letters or fewer that is not ordinary prose.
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
- The units table is closed: an answer in a unit outside it is the judge's to
  read, and code never charges a try for it. Deliberately outside it: `in`
  (a preposition; `inch`, `inches` and `″` after a number are read); `ft`,
  `feet`, `psi` and `mph` (held for an owner decision, because existing tests use
  them as the examples of an unreadable unit); `rpm` (the table holds `rad` at
  scale 1, so it cannot express the 2π between rpm and rad/s); euro and pound
  marks (one currency dimension, no exchange rate); the words `pound(s)` (mass,
  force or money) and `calorie(s)` (often a kilocalorie).
- `lb`/`lbs` are mass, `lbf` is force, `gal` is the US gallon, `cal` is the
  thermochemical 4.184 J. `Hz` is 1/s.
- A unit is a vector over (m, kg, s, currency, K, mol). `per cent` is `%`.
- `″` is read as `inch` only directly after a number.
- `units.parse_unit` imports `numparse.normalise` inside the function to break
  the import cycle.

## Related

`apollo/stages/_index`, `apollo/stages/scripts`.
