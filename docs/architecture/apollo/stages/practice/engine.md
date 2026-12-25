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
  `build_summary`; `TURN_LIMIT` 60, `MISS_LIMIT` 2,
  `MAX_REASKS` 2. Indexes are 0-based here and
  1-based on the wire.
- `engine.refuse(action, *, stage, opened, turns, pending)`: error code or
  `None`.
- `engine.read_message(state, script, message) -> Readings`.
- `engine.needs_judge(state, script, stage, readings)`.
- `engine.verify_quotes(judge, message) -> JudgeResult`: quotes are compared
  with case, apostrophes, dashes, spacing and thousands separators levelled. A
  `stated` item keeps its `number` and verdict when its quote is in the message,
  its number is a plain one that does not contradict the quote's digits, and a
  non-empty unit is backed by text in the quote (a quote need hold no digits:
  number words). That text is looked for with a plain `number` taken out; a
  number given in the student's words may hold the unit, so it stays. Otherwise `number` is empty and the verdict `unclear`. Only
  such an item can cost a try. A `same` item also keeps its number in `claimed`,
  which can only accept, and keeps its `quote` only when the quote is in the
  message and backs the unit.
- `engine.numeric_cell(reading, said) -> accept | charge | digits | reask`.
- `engine.decide(state, script, stage, action, readings, judge) -> Transition`
  for `open` and `answer`. A `retry` is decided as the action it re-runs.
- `view.practice_view(...)`: names and statuses only, plus `in_flight`.

## Rules (Walkthrough)

The judge reads and compares, code holds the charge (owner decision,
2026-12-24). The judge sees the saved value and unit of each open numeric check
and returns the transcription plus `same`, `different` or `unclear`. Nothing it
writes reaches the reply writer or the student.

- It runs on every typed answer, except when the whole message is one number
  with an optional unit that code reads as right and no explanation or formula
  check is open. That number is accepted with no call.
  `Transition.cells[*].said`, which the pilot's log line prints, is `None`
  whenever code took a right value without the judge's verdict.
- **What can cost a try** (and every other outcome of an item that is not
  `same`): code reads `judge_numeric` of the verified `number unit` when there is
  one, else of the raw message, then `numeric_cell`:

  | code reads | judge says | result |
  |---|---|---|
  | correct, correct_rounded, unit_missing | same | accept |
  | unit_unknown, ambiguous, no_number, nothing | same | accept |
  | wrong, wrong_unit | different | charge the try |
  | too_coarse | any | ask for more digits, free |
  | anything else | any | free re-ask |

  One exception: a value accepted only through the student's own earlier slip
  (`carried`) stands over `different`, because the judge compares with the saved
  value. Two `stated` items for one check, or one whose number already satisfied
  another check, count as `unclear`. A number satisfies a check only by being
  accepted: one asked for more digits leaves it free for the step's other check. With no judge nothing can be charged.
- **What a `same` accepts** (owner decision, 2026-12-24: "1 and a 1/2 should
  work"). When the table above does not accept and the one item says `same`,
  `_agreed` takes the judge at its word unless code can show otherwise. The
  number need not be written in the message. In words:

  | the judge's `same` | result |
  |---|---|
  | its number is one code reads whole (a decimal, a/b, a closed form) and it is right with its unit, or code cannot settle it (unknown unit, several numbers) | accept |
  | the same, but too few digits | ask for more digits, free |
  | the same, but clearly wrong, a wrong unit, a later step's value, or a number that satisfied another check | free re-ask |
  | its number is one code cannot read (words, a mixed number) | accept, unless its unit measures something else |
  | its quote is not in the message, or does not back its unit | accept only if code also reads a right value in the raw message, else as above |

  In the last two rows a right value code reads in the raw message is that
  check's answer, so if it already satisfied another check the result is a free
  re-ask.

  Code never reads the raw message to overrule a `same`, so a judge that states
  the wrong number and calls it `same` is believed when that number is right:
  "206 kPa" stated as 194 is accepted.
- A value only the judge could read is stored in `reported` with `value: null`.
- A re-ask verdict is `no_number`, a half-read outcome, or `ask_again` (code and
  the judge disagree); it carries no cause.
- Explanation checks: `right` closes, `wrong` costs a try, `partly` asks for the
  missing part (`more`), a missing or `unclear` item asks again (`explanation`).
  A formula code cannot read is accepted only on `right` (`unverified`).
- Two free re-asks in a row on one step for messages classed as `answer`; the
  third closes the step as `shown` with `misses` unchanged. Progress or a charged
  miss clears the count; other kinds of message leave it.
- A number that answers another check is credited to it and is no miss on the
  check being read; the message's other numbers are then tried for that check,
  for acceptance only.
- A result of a later step is kept in `early` and satisfies its check when the
  step is reached; a step covered that way closes as `own` in the same turn. It
  is read by code alone, as the number judged for a current check or after
  `<symbol> =`.
- A fully read wrong value that was charged is stored in `reported` (not a wrong
  unit), so a carried slip is accepted later. An early value's `turn_index` is
  the attempt's turn number.
- At most one miss a turn. The second closes the step as `shown`. An unmet idea
  is no miss when the message made other progress or something in it was not
  settled. A closed step is never reopened.
- An off-topic or question turn changes only `turns`, unless a value in it was
  accepted. A typed hint request is a question.
- The usual mistake is named at step entry, once.
- One info line per decision: stage, step, kind, miss, closed steps. `cells` on
  the transition is logged by `turn` per numeric check. No student text and no
  value.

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
