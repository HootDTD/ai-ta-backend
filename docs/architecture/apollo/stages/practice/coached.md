---
doc: apollo/stages/practice/coached
description: Stage 3, Coached - the plan, steps worked in the student's own order, three hints, and what it takes to charge a miss when the step is only the judge's guess.
owns:
  - apollo/stages/practice/coached.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/engine
  - apollo/stages/practice/turn-store
  - apollo/stages/script_schema
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/coached

Pure code, no model call. It builds on `engine`'s types and helpers, so `engine`
imports it only inside `read_message` and `decide`.

## Interface

- `open_checks(state, script)`: the unmet checks of undone steps as
  `OpenCheck(step, check_index, check)`. A position in it is the **flat check
  number** the judge uses in `idea` and `stated`. `matched_step` and
  `reasons[].step` are 0-based step positions.
- `read_coached(state, script, message)`: `Readings` with `by_step` (the
  ordinary reading of each undone step), `named_symbols` and `has_number`.
- `next_hint(state)`: `(step, "step" | "formula")` or `None`.
- `decide_coached(state, script, action, readings, judge)` for `open`, `answer`
  and `hint`. `more_help` is the engine's drop.

## Rules

- `state.current` stays null. The judge is asked on every answer. The result
  says which step its verdicts and asks are about in `Transition.step`.
- **Credit.** A result code accepts counts only when tied to its check: an idea
  or `stated` item names the check, `matched_step` is its step, the message
  writes `<symbol> =`, or it is the final answer (not for a `weak` one). So a
  repeated given closes nothing.
- **Reason.** A step closes when its checks are met and its reason is given.
  Without it, `ask reason`. Several steps may close in one message. A reason is
  given by a verified `reasons` row, only when
  - the step already owes just its reason (`needs_reason`): the message answers
    Hoot's "why"; or
  - the message works the step and is not a plan turn. Working it means a result
    that counted, a verified `stated` item, `<symbol> =` or a symbolic expression
    code read. A number that is only in the unit of a check does not: it may
    repeat a given.

  An idea check that counts gives the reason too. A **plan turn** (the message
  whose `plan_verdict` is taken as `reaches` or `fails`) gives no reason and
  closes no idea check, whatever the judge found in it, so a drop to Guided
  carries none either. A message that ends as `kind=plan`, a plan judged
  `unclear` included, stores no reason. A student who starts working without a
  plan is not on a plan turn unless the judge reads that message as one.
- **Plan.** Until stated: `reaches` accepts, `fails` keeps the student's failing
  words, anything else waits. No miss, and a give-up offers a hint. On such a
  free turn, a value (or expression) of `matched_step` that would cost a try after
  a plan sets `Transition.wrong_value`: Hoot says it is wrong, gives no value, and
  no try, state or kind changes (owner decision, 2026-12-24). A credited
  result also starts the attempt, and an unclear plan is then left out of the
  transition so no reply asks for one. While no step is done, an unaccepted plan
  may be restated.
- **A judge-accepted value is progress** (owner decision, 2026-12-24), exactly as
  one code could read: before a plan the other step's wrong value can then cost a
  try, and a give-up that newly accepts another step's value is not charged.
- **Miss**, at most one a turn. A number costs a try only when
  `engine.numeric_cell` says `charge` (code and the judge agree it is wrong) for
  a check of `matched_step`, no open check of any step takes it (else `ask
  which_step`) and it was not already accepted. A charge the step is not sure of
  is `ask confirm` and its cell is logged as `reask`. An idea judged `wrong` on
  `matched_step`, or a give-up (charged to the first undone step without a
  match), is a miss as in `engine`. A declined message is never one.
- Re-asks are not counted here: nothing is shown for them, since no step ever is.
- The usual mistake goes with a step's first miss. A hint or "I need more help"
  is offered from the second miss and on a give-up. No step is ever `shown`.
- `matched_step` null with nothing credited: `unverifiable` when the judge says
  the route cannot be checked, else `ask which_step` if there is a number. A
  done `matched_step` is a question.
- A charged give-up asks nothing, and a question only for a missing reason. Once
  something on a step counted, Hoot does not ask for its other parts: that would
  say what to do next.
- **Asks and verdicts** name only checks the message touched: a verified `stated`
  value, an `idea` item on an idea check, `<symbol> =`, a symbolic expression code
  read, or a number in a unit of the check's kind. An `idea` item on a symbolic
  check is not a touch: the judge answers for every one, on any message. When a
  matched step would be asked about and nothing was touched, one ask with
  `check=None` (`value`, `confirm`, `explanation` or `plain_form`) names no
  quantity and no unit. A message that touched any check gets no such ask.
- **Completion.** Every step closed, or the final answer's step closes. Then the
  steps left close as `hint`, or as `own` with `own_route`.
- **Hints.** Three for the attempt. Each goes to the first undone step that does
  not owe its reason: name and nudge (`step`), then its formula. A step with
  both, or none left, is a `hint_offer` for `more_help` and spends nothing. The
  third also offers `more_help`.

## Tests

`practice/tests/test_coached.py`, `test_coached_properties.py`,
`test_coached_recap.py`.

## Env flags

None.
