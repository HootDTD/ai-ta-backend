---
doc: apollo/stages/number-note
description: The wrong-number note of a graded report — one model transcription of the stated values, checked against the student's words, judged by code.
owns:
  - apollo/stages/number_reader.py
  - apollo/stages/number_note.py
related:
  - apollo/stages/_index
  - apollo/stages/exam/routes
  - apollo/conversation/handlers/chat
  - apollo/stages/rounding
  - apollo/stages/structured-llm
last_verified: 2026-12-25
stub: false
---

# apollo/stages/number-note

Rule 18, the note half: a wrong final number is pointed out. No credit changes.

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
- `async number_note.with_number_note(db, payload, *, stage, attempt_id,
  problem_id) -> dict`: a Done payload plus `NOTE_KEY`, or the same
  object. Never raises an `Exception`. Callers: `apollo/api.py`
  (`_done_by_stage`, after the top-up) and `handlers/chat` (both turns that end
  in Done, behind the latch at the call).

## When it runs and where it is kept

- Only with the stages latch on, and only for the Exam, or for a Teach Apollo
  grade made on reasoning (the spec changes that report only there). The first
  grade's `grading_provenance.reasoning_rule` says so; the switch is not read
  here (`done.py` is its one caller), and a Jev course, where the rule is inert,
  gets no note. A replay serves what is stored, whatever the switch says now.
- The model is asked only on a first grade (no `already_graded`), which the
  grading claim gives once per attempt. No student text, more than
  `MAX_ATTEMPT_CHARS`, no usable script, an empty one or one without a numeric
  answer: no call.
- No transaction is open during the call, which is cut off at the timeout in
  `STAGE_CALLS["number_reader"]`.
- Stored under `number_note` in `stage_attempts.report` (Exam) or
  `problem_attempts.diagnostic_report` (Teach Apollo), by a Core update of that
  column. Every later read serves that string: the Exam replay and snapshot
  through the stored report, a Teach Apollo replay by reading the column.
- A note that was not stored is not shown. A failure or timeout stores nothing,
  is not retried, and logs `apollo_number_note_failed` with the exception's class
  name only. A first grade that reached the call logs `apollo_number_note`
  with `outcome` = `not_stated`, `no_miss` or `noted`.
- Database statements run inside savepoints: a failed one leaves the caller's
  session usable without `rollback()`, which would expire rows chat still holds.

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
A copied fraction also fails if any message holds a whole number directly before
it (`1 1/2`, `1-1/2`, `1 and a 1/2`, `one and 1/2`): it is the end of a mixed
number, and judged alone it could call a right answer wrong.

## When there is no note

- The script is not numeric, or no numeric check has the answer's symbol.
- No final value is stated, or different values are offered with no choice
  between them (the reader's prompt; code cannot tell).
- `judge_numeric` on `number unit` is not a miss (`wrong`, `wrong_unit`).
- The quote read on its own is accepted, too coarse or has an unknown unit:
  the copy may have dropped what the quote holds.
- The last student message holding the quote, or a later one, read on its own is
  accepted. An earlier message does not count: that value was replaced.

Each value is judged against its own check alone, so one that equals another
step's value is still a miss (`early` is for a practice turn, not a report).

The note names the first earlier value that misses by the same test, else the
final step. `wrong_unit` uses the same words as `wrong`: saying only the unit
is wrong would confirm the expected number.
