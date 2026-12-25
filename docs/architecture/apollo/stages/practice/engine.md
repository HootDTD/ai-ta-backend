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
last_verified: 2026-12-25
stub: false
---

# apollo/stages/practice/engine

Pure code: no database, no model call, no SymPy.

## Interface

- `state`: `PracticeState` and its parts (the `app.stage_attempts.practice_state`
  shape), `new_state`, `load_state` (empty object gives `None`), `dump_state`,
  `build_summary`; `TURN_LIMIT` 60, `MISS_LIMIT` 2, `HINT_LIMIT` 3,
  `MAX_REASKS` 2. Indexes are 0-based here, 1-based on the wire.
- `engine.refuse(action, *, stage, opened, turns, pending)`: error code or `None`.
- `engine.read_message(state, script, message) -> Readings`.
- `engine.needs_judge(state, script, stage, readings)`.
- `engine.verify_quotes(judge, message) -> JudgeResult`: quotes must be the student's words (case, apostrophes, dashes, spacing and thousands separators levelled). A `stated` item keeps `number` and verdict, and so can cost a try, only with a quoted, plain number that fits the quote's digits (number words have none) and a unit the quote backs outside that number; else `number` is empty and the verdict `unclear`. Such a `different` item with a quoted, backed unit keeps its number in `disputed` (charge only). A `same` item also keeps its number in `claimed` (accept only) and its `quote` when that is quoted and backs the unit (a number in words may hold the unit). Unquoted ideas are `unclear`, unquoted `reasons` rows and `plan_failing_quote` are dropped, and `reaches` needs a verbatim `plan_quote`.
- `engine.numeric_cell(reading, said) -> accept | charge | digits | reask`.
- `engine.decide(state, script, stage, action, readings, judge) -> Transition`
  for `open`, `answer`, `hint` (Guided and Coached) and `more_help`. A `retry`
  is decided as the action it re-runs. Stage 3 goes to [coached](coached.md).
  `Ask.check` is `None` for an ask about no particular check (Coached).
- `engine.next_hint(step)`: `nudge`, `formula` or `None`. A step whose formula
  the student named still has its nudge.
- `view.practice_view(...)`: names, statuses, each listed step's `misses` (tries
  charged on it, 0 if not reached) and `in_flight`; no values.

## Rules (Walkthrough)

The judge reads and compares, code holds the charge (2026-12-24). It sees the saved value and unit of each open numeric check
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
  another check, count as `unclear`. Only an accepted number satisfies a check
  (one asked for more digits does not). With no judge nothing can be charged.
- **A wrong fraction or number in words** costs a try too (owner decision, 2026-12-24). `_disputed` charges a `different` item on the judge's own number when code reads that number (decimal, a/b, closed form) with its unit as a clear miss. Free re-ask as before when code cannot read it, when the message or the quote reads as right, the message's last number is too short, the number satisfied another check, the quote has digits the number does not restate (`_restates`), a unit the student did not write sits on a right number, or it may be a piece of what was written (`_is_piece`: a mixed number, "3 x 1/2", "1/2 squared"). A turn that costs nothing is decided as if the number had never been read.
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

  A right raw value used by the last two rows must not have satisfied another
  check (else free re-ask). Code never reads the raw message to overrule a
  `same`: "206 kPa" stated as 194 is accepted. At [coached](coached.md) a check
  accepted this way is progress, as one code reads is (owner decision, 2026-12-24).
- A value only the judge could read is stored in `reported` with `value: null`.
- A re-ask verdict is `no_number`, a half-read outcome, or `ask_again` (code and the judge disagree); it carries no cause.
- Explanation checks: `right` closes, `wrong` costs a try, `partly` asks for the
  missing part (`more`), a missing or `unclear` item asks again (`explanation`).
  A formula code cannot read is accepted only on `right` (`unverified`).
- Two free re-asks in a row on one step for `answer` messages; the third closes the step as `shown` with `misses` unchanged. Progress or a charged
  miss clears the count; other kinds of message leave it.
- A number that answers another check is credited to it and is no miss on the
  check being read, even when the judge transcribes it as this check's value;
  the other numbers are then tried for that check, for acceptance only.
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
- A step closes only when every check is met and its reason is given: the judge's verified `gave_reason`, or a met idea check, on this or an earlier turn. Checks met without one set `needs_reason` and ask `reason`; no miss. The judge is asked until the reason is given.
- No usual mistake at step entry; it is said on the step's first miss.
- A first miss that leaves the step open gives the next hint: the nudge, then the formula name (no hint on a miss once the formula is named). `action: hint` gives the same with no miss; with none left, or when only a reason is owed, the turn is a `hint_offer` for `more_help` and nothing is spent. A typed hint request is a `hint_offer`.
- The formula name is revealed by the second hint, or when the student's message writes it (`Readings.names_formula`, whole words). The judge's `named_formula` only sets `Transition.chose_formula`. Hoot may say which values go where only once a hint is spent on the step ([tutor](tutor.md)).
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
