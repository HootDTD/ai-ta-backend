---
doc: apollo/stages/practice/engine
description: The stored practice state, the code that decides what one Walkthrough turn does, and the practice view sent to the client.
owns:
  - apollo/stages/practice/state.py
  - apollo/stages/practice/engine.py
  - apollo/stages/practice/view.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/rounding
  - apollo/stages/script_schema
  - apollo/persistence/stage-models
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/engine

Pure code: no database, no model call, no SymPy.

## Interface

- `state`: `PracticeState` and its parts (the `app.stage_attempts.practice_state`
  shape), `new_state`, `load_state` (empty object gives `None`), `dump_state`,
  `build_summary`; `TURN_LIMIT` 60, `MISS_LIMIT` 2. Indexes are 0-based here and
  1-based on the wire.
- `engine.refuse(action, *, stage, opened, turns, pending)`: error code or
  `None`.
- `engine.read_message(state, script, message) -> Readings`.
- `engine.needs_judge(state, script, stage, readings)`.
- `engine.verify_quotes(judge, message) -> JudgeResult`: an accepting verdict
  without the student's own words (whitespace aside) is downgraded, and a
  `stated` item is dropped unless its quote is in the message, its number is
  whole in the quote and a non-empty unit is backed by text in the quote.
- `engine.decide(state, script, stage, action, readings, judge) -> Transition`
  for `open` and `answer`. A `retry` is decided as the action it re-runs.
- `view.practice_view(...)`: names and statuses only, plus `in_flight`.

## Rules (Walkthrough)

- The model reads the answer, code does the maths. The judge is asked before any
  miss is charged, and before a student is asked again about a unit or a number
  (`unit_unknown`, `ambiguous`). It can remove a miss by calling the message a
  `question` or `off_topic`, or by transcribing what was written (`stated`:
  check, number, unit, quote). Where the raw reading was not accepted (a miss,
  nothing, `no_number`, `unit_unknown`, `ambiguous`), `judge_numeric` on
  `number unit` replaces it; a number that already satisfied a check is not
  charged against another. Only code says right or wrong.
- A half-read number (`too_coarse`, `unit_unknown`, `ambiguous`) is asked again:
  no miss, nothing stored. A number that answers another check is credited to it
  and is no miss on the check being read; the message's other numbers are then
  tried for that check, for acceptance only.
- A result of a later step is kept in `early` and satisfies its check when the
  step is reached; a step covered that way closes as `own` in the same turn. It
  is found as the number judged for a current check, or after `<symbol> =`.
- A fully read wrong value is stored in `reported` (not a wrong unit), so a
  carried slip is accepted later. An early value's `turn_index` is the attempt's
  turn number.
- At most one miss a turn. The second closes the step as `shown`. An unmet idea
  is no miss when the message made other progress or something in it could not
  be read. A closed step is never reopened.
- An off-topic or question turn changes only `turns`, unless code accepted a
  value in it. A typed hint request is a question.
- The usual mistake is named at step entry, once.
- One info line per decision: stage, step, kind, miss, closed steps. No student
  text and no value.

## Plug points for Guided and Coached

`_needs_judge_guided`, `_needs_judge_coached`, `_decide_guided` and
`_decide_coached` raise `NotImplementedError`. Also theirs: the stage branch of
`refuse`, and `view`'s `steps`, `hints` and `awaiting`, which are Walkthrough's
for every stage today.

## Tests

`practice/tests/_builders.py` stores scripts for packaged problems through the
authoring evaluator and plays messages through the engine.

## Env flags

None.
