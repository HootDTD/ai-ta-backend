---
doc: apollo/stages/exam/routes
description: The Exam (stage 5), its message route, verdict check, submit and snapshot keys.
owns:
  - apollo/stages/exam/message.py
  - apollo/stages/exam/routes.py
  - apollo/stages/exam/snapshot.py
  - apollo/stages/exam/submit.py
  - apollo/stages/exam/verdicts.py
related:
  - apollo/stages/exam/_index
  - apollo/conversation/routing/router
  - apollo/stages/errors
  - apollo/conversation/handlers/done
  - apollo/stages/snapshot
  - apollo/stages/number-note
last_verified: 2026-12-24
stub: false
---

# apollo/stages/exam/routes

## Interface

- `routes.router`: included once in `apollo/api.py`, so its routes are served
  under `/apollo`.
- `POST /sessions/{session_id}/exam/message`, body `{message}`: owner and course
  member only. `accept_exam_message(db, *, session_id, message)` commits one
  student row and answers `{received: true, message: {id, turn_index,
  content}}`. No model call, no Apollo row; only blank and length are read. NUL
  and unpaired surrogates, which Postgres cannot store, are dropped first
  (`indexing.text_sanitization.storable_text`, shared with Teach Apollo chat).
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  the Exam's session-snapshot keys, `{exam: {state}}` plus a top-level
  `report` once graded; `stages/snapshot` calls it. Read-only.
- `async handle_exam_done(db, *, neo, session_id, user_id, ctx) -> dict`: what
  `POST /sessions/{session_id}/done` runs for a stage 5 session while the latch
  is on: the Done payload, graded now or replayed. `user_id` is not read.
- `async require_every_verdict(coverage, spans, *, graded_ids, readjudicate,
  attempt_id) -> (coverage, spans)`: called by Done for an Exam. When a graded id has no
  `procedure_scores` entry it awaits `readjudicate()` once and takes only those
  ids, their spans included, from the second pass; the inputs are not mutated.
  An id still missing raises `CoverageGradingError(stage="exam_missing_verdict")`;
  node ids are logged, and only their count reaches the 503 body.

## Data flow

`accept_exam_message`, in this order:

1. No query: `stages_not_enabled` (latch off), `empty_message`,
   `message_too_long` over 8,000 characters (`MAX_MESSAGE_CHARS`).
2. `SELECT phase ... FOR UPDATE` on the session row.
3. `require_stage_session(stages=(EXAM,), write=False)`, a new statement so it
   sees what a submit committed while the lock was waited for.
4. `session_closed`, then `session_frozen` (the attempt has a result, or
   `snapshot.grading_is_running`), then `problem_withdrawn`, then `problem_already_practiced`.
5. `message_too_long` when this attempt's student rows plus this message pass
   24,000 characters (`MAX_ATTEMPT_CHARS`).
6. Insert at the session's highest `turn_index` + 1, commit.

`handle_exam_done`:

1. Only while the attempt is not graded: `session_closed`, then
   `problem_withdrawn`, then `problem_already_practiced`. A graded attempt is
   never refused.
2. Graded and withdrawn: `stages/replay.replay_stored_grade` (`handle_done` looks
   the problem up in the teachable pool). Otherwise
   `handle_done(..., stage=EXAM)`; its `EmptyAttemptError` becomes `EmptyExamError`
   (409 `empty_attempt`, Exam wording).
3. Done writes `topics` and `feedback` to `stage_attempts.report` in the grade's
   commit, in a savepoint. A first grade (no `already_graded` in the payload)
   writes them again in its own commit, only where `report` is still NULL. Either
   failure is logged (`apollo_exam_report_not_stored`) and the grade stands.
   `REPORT_KEYS` also names `number_note`, which neither write holds:
   `stages/number-note` adds it to the same column afterwards, and the replay and
   the snapshot serve it from there.
4. Replay: the stored `report` is merged over the payload. Nothing is written and
   no XP is paid.

`snapshot.build`:

- `exam.state`: `graded` (attempt result), else `grading`
  (`grading_is_running`: phase `SOLVING`, claim live), else `writing`.
- A claim older than `_STALE_CLAIM_AFTER` (`handlers/done`) reads as `writing`:
  a grade that died keeps its claim, `/retry` refuses stage 5, and a new submit
  may take a claim that old. The message route asks the same predicate, so a
  session shown as `writing` accepts a message.
- `report`: `rubric`, `diagnostic_narrative`, `coverage` from done's
  `_stored_grade_payload`, plus the stored `topics` and `feedback`; no XP, no
  replay flag. A stored grade that cannot be read is logged and leaves it out.

## Invariants & gotchas

- The lock is what makes a message racing a submit either part of the graded
  transcript or refused: the grading claim updates the same row.
- The session row is locked, never updated: a stale grading claim is recognised
  by its `updated_at`.
- Accepted gap: if both `report` writes fail, or the first fails and the process
  dies before the second, every replay is without `topics` and `feedback`.
- Logs carry ids, turn index and length, never the text.

## Env flags

`APOLLO_STAGES_TABLES_READY`. The course list is not read here.
