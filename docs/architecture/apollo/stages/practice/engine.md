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
  `build_summary`; `TURN_LIMIT` 60, `MISS_LIMIT` 2, `HINT_LIMIT` 3,
  `MAX_REASKS` 2. Indexes are 0-based here and
  1-based on the wire.
- `engine.refuse(action, *, stage, opened, turns, pending)`: error code or
  `None`.
- `engine.read_message(state, script, message) -> Readings`.
- `engine.needs_judge(state, script, stage, readings)`.
- `engine.verify_quotes(judge, message) -> JudgeResult`: a verdict stands only
  on the student's own words, compared with case, apostrophes, dashes, spacing
  and thousands separators levelled. A failed quote makes the item `unclear`
  and, for `stated`, empties its `number`. A `stated` quote need hold no digits
  (number words); when it has digits the number must be one of them, whole, and
  a non-empty unit must be backed by text in the quote.
  A `reasons` row needs its words too, `reaches` without a verbatim `plan_quote`
  becomes `unclear`, and an invented `plan_failing_quote` is cleared.
- `engine.numeric_cell(reading, said) -> accept | charge | digits | reask`.
- `engine.decide(state, script, stage, action, readings, judge) -> Transition`
  for `open`, `answer`, `hint` (Guided and Coached) and `more_help`. A `retry`
  is decided as the action it re-runs. Stage 3 goes to [coached](coached.md).
  `Ask.check` is `None` for an ask about no particular check (Coached).
- `engine.next_hint(step)`: `nudge`, `formula` or `None`.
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
- Code reads `judge_numeric` of the verified `number unit` when there is one,
  else of the raw message, then `numeric_cell`:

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
  another check, count as `unclear`. With no judge nothing can be charged.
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
  check being read, even when the judge transcribes it as this check's value; the message's other numbers are then tried for that check,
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

## Rules (Guided)

Walkthrough's answer path (`_answer_in_order`), with these differences.

- Numbers go through the same table. A reason newly given counts as an answer, so
  that turn is no re-ask; after two free re-asks the step is `shown` here too.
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
done, which becomes the step in play. Every undone step's misses and re-asks
reset to 0, and a step that had a miss stays `retried`. In Walkthrough a step with all checks met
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
