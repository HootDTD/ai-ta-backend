---
doc: apollo/overseer/reasoning-guard
description: The two code guards of "grade on reasoning" — a quoted-reasoning gate and hidden worked-out numbers.
owns:
  - apollo/overseer/reasoning_guard.py
related:
  - apollo/overseer/transcript-coverage
  - campaign/reasoning-replay
last_verified: 2026-12-24
stub: false
---

# Overseer reasoning guard — spec rule 18 in code

Used by [transcript-coverage](transcript-coverage.md) only when `reasoning_rule` is true (a course in
`APOLLO_REASONING_GRADING_COURSE_IDS`). Off, none of it runs. The prompt wording alone failed both
patterns of the rule (`docs/_archive/experiments/2026-12-24-apollo-grading-on-reasoning.md`).

## Interface

- `given_numbers(problem)` — values in `problem_text` and `given_values`.
- `mask_numbers(text, givens)` — other numbers in digits (leading decimals like `.75` included)
  read `#`, except an exponent, or 0-4 / 100 beside an operator or a symbol. A fraction (`1/4`) is
  one value only before punctuation or the end of the text. A sign after `=` goes with it.
- `original_span(span, messages, givens)` — a quote of a masked message, back in the student's words.
- `reasoning_quotes(client, *, model, problem_text, transcript)` — one structured call that sees no
  rubric; returns only quotes found in one student message. Raises on provider or parse errors.
- `REASONING_GATE_TEXT` — the gate's wording and schema, hashed into the rule version.

## Data flow

Mask the dialogue -> gate (`_states_reasoning`, 2 attempts) -> no quote: every graded idea is
credit 0, basis `absent`, and the grader is NOT called. Otherwise the grader gets the masked
dialogue, tally quotes and flagged quotes (tally `conflicting` shown as `tentative`), and its
evidence spans are mapped back before validation.

## Invariants & gotchas

- A gate that fails twice raises `CoverageGradingError(stage="transcript_adjudication")`. It never
  decides a zero.
- The rubric items are NOT masked. A rubric item that is itself a numeric answer can therefore read
  as unmet: measured on stored attempts, and the reason the switch stays off (report
  `docs/_archive/experiments/2026-12-24-apollo-grading-on-reasoning-rework.md`).
- Still visible, so a wrong one can cost credit: values equal to a given, exponents, 0-4 / 100
  beside an operator or symbol, fractions followed by a unit or a word (`3/2 m/s`) or straight
  after `*`, `/`, `^`, `)`, a minus sign not after `=`, and numbers in words.
- One extra model call per graded attempt under the switch; the Exam's re-adjudication repeats it.
- Changing either wording needs a new replay.
