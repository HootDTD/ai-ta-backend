---
doc: apollo/stages/number-note
description: The wrong-number note of a graded report — one model transcription of the stated values, checked against the student's words, judged by code.
owns:
  - apollo/stages/number_reader.py
  - apollo/stages/number_note.py
related:
  - apollo/stages/_index
  - apollo/stages/rounding
  - apollo/stages/structured-llm
last_verified: 2026-12-24
stub: false
---

# apollo/stages/number-note

Rule 18, the note half: a wrong final number is pointed out. No credit changes.
The pure parts only; nothing calls them yet.

## Interface

- `number_reader.read_stated_values(script, *, problem_text, messages) ->
  StatedValues(final, earlier)`: one blocking `number_reader` call, lets
  `StructuredLLMError` out. `earlier` is keyed by check symbol. No call for a
  script without a numeric final answer.
- `Stated(number, unit, quote)`, `.text` = number and unit.
- `numeric_checks(script)` and `split_final(script)` (the final answer's check
  and every other numeric check, or `None`).
- `number_note.build_note(script, stated, messages) -> str | None`, stored
  under `NOTE_KEY`.

## What is sent

The problem text, the symbol, step name and unit of the final quantity and of
each other numeric check, and the student's messages. Never an expected or
claimed value, worked line, tolerance, diagnostic, expression or reference
solution. The reply holds no right/wrong field.

## Checks on the reply

A value counts as stated only if its quote is inside one student message
(whitespace collapsed), its number holds a digit and stands whole in the quote,
its unit is empty or inside the quote, and number and unit are at most 40
characters. `earlier` entries with an unknown or repeated symbol are dropped.

## When there is no note

- The script is not numeric, or no numeric check has the answer's symbol.
- No final value is stated.
- `judge_numeric` on `number unit` is not a miss (`wrong`, `wrong_unit`).
- The quote read on its own is accepted, too coarse or has an unknown unit:
  the copy may have dropped what the quote holds.
- Any one student message read on its own is accepted.

The note names the first earlier value that misses by the same test, else the
final step. `wrong_unit` uses the same words as `wrong`: saying only the unit
is wrong would confirm the expected number.
