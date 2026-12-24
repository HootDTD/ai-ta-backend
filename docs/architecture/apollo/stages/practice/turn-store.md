---
doc: apollo/stages/practice/turn-store
description: The database transactions of one practice turn (claim, finish, release) and what completing a problem writes - recap, XP and session phase.
owns:
  - apollo/stages/practice/turn_store.py
  - apollo/stages/practice/finish.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/engine
  - apollo/stages/practice/coached
  - apollo/stages/practice/routes
  - apollo/persistence/progress-repo
  - apollo/persistence/stage-models
  - apollo/stages/errors
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/turn-store

No model call here, and no transaction stays open for one.

## Interface

- `turn_store.accept_turn(db, *, context, action, message, client_rev) ->
  AcceptedTurn(token, state, stage, started_stage, opened, student_message,
  session_id, user_id)`: claims the stage row, reads the session status from the
  database, applies `engine.refuse`, stores the student row (`answer` only),
  commits. `retry` returns the pending row and stores nothing. `state` is `None`
  until opened.
- `turn_store.finish_turn(db, *, accepted, context, state, stage, reply:
  Reply(content, step, action, citations, usage, fallback), completion=None) ->
  FinishedTurn(reply_id, rev, progress, recap)`: stores the state, sets
  `opened_at` once, inserts Hoot's row, commits. `completion` is the script,
  passed on the turn that finishes the problem. `stage` is the claimed stage or
  the one below it; anything else raises `ValueError` before any write.
- `turn_store.release_turn(db, *, attempt_id, token)`: rolls back and clears
  the claim. Never raises. The turn runner calls it for any failure between
  accept and finish.
- `turn_store.current_view(db, attempt_id)`, `view_of(row, messages)`,
  `pending_turn(messages)`, `in_flight(row, now)`: the `practice` object, read
  now or built from a stage row and its attempt's messages.
- `finish`: `is_repeat`, `practice_xp`, `build_recap`, `serve_recap`,
  `progress_envelope`, `read_progress`.

## Invariants

- `practice_rev` is the fencing token: claim, finish and release each update the
  stage row only `WHERE practice_rev` equals the value they hold, and raise it.
  Writes are Core statements; `StageAttempt` objects are never assigned to.
- A claim is fresh for 90 s (`PRACTICE_TURN_STALE_AFTER`); after that another
  turn takes it and the old owner's finish is refused with nothing written.
- Refusals of accept write nothing. A lost claim is explained as finished (with
  the recap), in progress, or out of date.
- The stage row lock serialises one attempt's turn indexes. Another writer of
  the same session taking an index redoes the whole transaction, three tries.
- Rows: `role` `student` or `apollo`, both with `attempt_id`; Hoot's has intent
  `hoot_tutor` and `metadata.tutor {step (1-based), action, citations, usage,
  fallback}`. `apollo/handlers/chat.py` persistence helpers are not used.

- The recorded stage is the lowest one used (rule 21): `stage` is written in the
  same guarded update as the state, so a drop and a finishing answer sent with
  one rev cannot both land, and XP and the repeat rule read what was recorded.

## Completion (contracts 6.6)

One commit holds: `practice_completed_at`, `xp_awarded`, the state with the
recap, the reply row, `apply_xp(commit=False)` and the session phase `REPORT`.

- XP: 10, 20 or 30 by the recorded stage, times the difficulty multiplier, a
  quarter when another attempt at the same problem and stage was completed.
- The stored recap has no `progress` and no `next.ready`. `serve_recap` adds
  both, readiness from today's picker pool with the picker's reason texts.
- Recap: steps the final answer closed in Coached (`own_route`) are one row,
  "Your own route", where the first of them is; rows are numbered 1..n.
  `mistakes` covers steps with a miss or `retried`, so a drop keeps them.
- No grade: no attempt result, diagnostic report, grading run or learner-model
  row. `read_progress` only reads; `load_progress` would commit.

## Tests

`practice/tests/test_turn_store.py`, `test_finish.py`, `test_coached_recap.py`,
`test_snapshot.py` (SQLite); `tests/database/test_apollo_practice_turn_store_postgres.py`
(concurrency), `test_apollo_practice_drop_down_postgres.py` (the lowest stage
used) and `test_apollo_practice_runtime_postgres.py` (row security).

## Env flags

None of its own.
