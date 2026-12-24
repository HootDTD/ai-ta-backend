---
doc: apollo/stages/rounding
description: Rule 10 — whether a written number is the expected value rounded or too coarse, the one numeric and symbolic verdict built on it, and how Hoot writes a value.
owns:
  - apollo/stages/rounding.py
  - apollo/stages/numeric_verdict.py
related:
  - apollo/stages/_index
  - apollo/stages/numparse
  - apollo/stages/exprread
  - apollo/stages/safe_expr
  - apollo/stages/script_schema
last_verified: 2026-12-24
stub: false
---

# apollo/stages/rounding and numeric_verdict

## Interface

- `accept(expected, written, quantum, tol) -> bool`. With `d` the difference in
  magnitude, `-(tol + quantum) < d <= tol + quantum/2`: rounded or truncated at
  the writer's own precision. `quantum == 0` (exact fraction, closed form):
  `|written - expected| <= tol + 1e-9*|expected|`.
- `is_too_coarse(expected, written, quantum)`; never within `1e-9*|expected|`.
- `needed_sig_figs(x, cap=6)`, `written_sig_figs(value, quantum)` (99 when
  exact), `half_unit(x, sig)` (0 when `sig` figures hold `x` exactly).
- `format_value(x, sig=6) -> str`: the text Hoot shows.
- `CARRY_SIG_FIGS = 3` (owner decision).
- `judge_numeric(message, check, *, inputs, reported, later) -> NumericVerdict`.
  `inputs` is `script_schema.evaluation_inputs`; `reported` is the student's own
  values by check symbol; `later` are the checks not reached. Without `inputs`
  no carried slip is looked for.
- `judge_symbolic(message, check) -> "correct" | "wrong" | "unreadable"`.

`NumericVerdict(outcome, rounded, cause, part, value, written, unit,
matched_symbol, carried)`, with `is_accepted` (`correct`, `correct_rounded`,
`unit_missing`) and `is_miss` (`wrong`, `wrong_unit`). `value` is the student's,
in the check's unit.

## Order of decision

1. The current check, in the student's unit: accepted, `too_coarse`, then the
   unit outcomes. An unknown unit is `unit_unknown` whatever the number.
2. Carried slip: the expression (arithmetic only) over the student's reported
   values, with no tolerance; `carried` names the values that differ.
3. `early`: a later check. 4. `ambiguous`: another number matches.
5. `wrong`, with a cause from `check.diagnostics` only for 4 or more written
   figures or an exact match, and only what every match shares.

## The rule for a miss

The misses are `wrong` and `wrong_unit`, the only outcomes that cost a try. One
gate (`_only_if_understood`) lets them stand only when the answer was fully
understood. Otherwise the outcome is:

- `unit_unknown`: the unit was not read in full, or (`wrong_unit` only) the
  message goes on after the unit (`4 m in one second`), or the scale-match gate
  applies.
- `ambiguous`: which number answers is a guess (`select_with_certainty`);
  another number in the message is not a miss; or the decimal-comma reading of
  `1,500` is not a miss.

Scale-match gate: where the check has a unit, a number that rule 10 accepts at
any *other* scale of that unit's dimension is `unit_unknown`, read unit or not
(`194, in kPa`, `14.4 (km/h)`, a bare `162.555` for 162555 Pa). Other scales:
table units of the same dimension, powers of ten for SI prefixes (squared and
cubed ones too, up to 4) and scale words (not deca or deci, so `19400` for 194000 stays wrong) and, where time is
in the dimension, 60, 3600 and 86400 either way. The check's own scale is not
one, so `4 kg` for 4 m/s stays a miss. Exception (owner decision): a bare
fraction where a percentage is asked stays `wrong_unit`. A unit of no listed
scale (`ft/s`) is covered only when something unit-like is read.

## Invariants & gotchas

- The script writer's claimed value, the cold solve and the student all go
  through `accept`.
- `accept` alone takes `1` for 0.5, because 1 is 0.5 rounded to units. Callers
  must also ask `is_too_coarse`: fewer than min(3, figures needed), or a value
  of at most 3 figures with one of them rounded away.
- Decimal at precision 50, inside `localcontext`; the process context is not
  changed.
- Only this module constructs a `NumericVerdict` in `apollo/stages` (an AST test),
  and no verdict holds an expected or diagnostic value.
- A closed form wins over its own digits: `pi/16` in prose is not 16. One that
  cannot be read is `no_number`, never a miss.
- A bare scale word (`10739 billion`, `5 thousand`) is a missing unit;
  `$10,739` alone where billions are asked is `wrong_unit`, and is asked again
  when any word follows.
- No SymPy, directly or indirectly.

## Related

`apollo/stages/numparse` supplies `(value, quantum)`; `exprread` the closed
forms and functions.
