---
doc: apollo/stages/practice/engine
description: The stored practice state, the code that decides what one turn does at Walkthrough and Guided (and dropping down), and the practice view sent to the client.
owns:
  - apollo/stages/practice/state.py
  - apollo/stages/practice/engine.py
  - apollo/stages/practice/view.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/coached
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
  `build_summary`; `TURN_LIMIT` 60, `MISS_LIMIT` 2, `HINT_LIMIT` 3. Indexes are 0-based here and
  1-based on the wire.
- `engine.refuse(action, *, stage, opened, turns, pending)`: error code or
  `None`.
- `engine.read_message(state, script, message) -> Readings`.
- `engine.needs_judge(state, script, stage, readings)`.
- `engine.verify_quotes(judge, message) -> JudgeResult`: an accepting verdict
  without the student's own words (whitespace aside) is downgraded, and a
  `stated` item is dropped unless its quote is in the message, its number is
  whole in the quote and a non-empty unit is backed by text in the quote. A
  `reasons` row needs its words too, `reaches` without a verbatim `plan_quote`
  becomes `unclear`, and an invented `plan_failing_quote` is cleared.
- `engine.decide(state, script, stage, action, readings, judge) -> Transition`
  for `open`, `answer`, `hint` (Guided and Coached) and `more_help`. A `retry`
  is decided as the action it re-runs. Stage 3 goes to [coached](coached.md).
- `engine.next_hint(step)`: `nudge`, `formula` or `None`.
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
- A result of a step not yet in play is kept in `early` and satisfies its check when the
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

## Rules (Guided)

Walkthrough's answer path (`_answer_in_order`), with these differences.

- A step closes only when every check is met and its reason is given: the judge's
  verified `gave_reason`, or a met idea check, on this or an earlier turn. Checks
  met without one set `needs_reason` and ask `reason`; no miss. The judge is asked
  until the reason is given.
- No usual mistake at step entry; it is said on the step's first miss.
- A first miss that leaves the step open gives the next hint: the nudge, then the
  formula name. `action: hint` gives the same with no miss; with none left, or
  when only a reason is owed, the turn is a `hint_offer` for `more_help` and
  nothing is spent. A typed hint request is a `hint_offer`.
- The formula name is revealed by the second hint, or when the student's message
  writes it (`Readings.names_formula`, whole words). The judge's `named_formula`
  only sets `Transition.chose_formula`.
- Early values covering a step enter it with `needs_reason`, unless its reason
  is already given.
- The view lists every step (`todo` when not reached). `state.step_names` are
  `safe_step_names`, set at the open.

## Dropping down (`more_help`)

One stage lower, never below 1, recorded in `dropped` with the first step not
done, which becomes the step in play. Every undone step's misses reset to 0 and
a step that had one stays `retried`. In Walkthrough a step with all checks met
closes, which can complete the problem. A drop leaves at least 10 turns under
`TURN_LIMIT`.

## Coached

At stage 3 `read_message` (with `current` null), `needs_judge` (always true) and
`decide` hand over to [coached](coached.md). The view then lists only done
steps, numbered in the order they were done, awaits `plan` until one is stated,
and has `hints.limit` 3 and `next_hint` `step`, `formula` or null.

## Tests

`practice/tests/_builders.py` stores scripts for packaged problems through the
authoring evaluator and plays messages through the engine.

## Env flags

None.
