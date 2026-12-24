---
doc: apollo/stages/exam/routes
description: The Exam (stage 5), its message route, verdict check and submit, and the snapshot stub.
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
last_verified: 2026-12-24
stub: false
---

# apollo/stages/exam/routes

## Interface

- `routes.router`: included once in `apollo/api.py`, so its routes are served
  under `/apollo`.
- `POST /sessions/{session_id}/exam/message`, body `{message}`: owner and course
  member only. `accept_exam_message(db, *, session_id, message)` answers
  `{received: true, message: {id, turn_index, content}}` and commits one student
  row. No model call, no Apollo row; only blank and length are read from the
  text.
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  extra session-snapshot keys. Returns `{}`; `stages/snapshot` calls it.
- `async handle_exam_done(db, *, neo, session_id, user_id, ctx) -> dict`: what
  `POST /sessions/{session_id}/done` runs for a stage 5 session while the latch
  is on. Returns the Done payload, graded now or replayed (`already_graded`).
  `user_id` is part of the route's call and is not read.
- `async require_every_verdict(coverage, spans, *, graded_ids, readjudicate,
  attempt_id) -> (coverage, spans)`: called by Done for an Exam. When a graded id has no
  `procedure_scores` entry it awaits `readjudicate()` once and takes only those
  ids, their spans included, from the second pass; the inputs are not mutated.
  An id still missing raises `CoverageGradingError(stage="exam_missing_verdict")`:
  the node ids are logged, and only their count reaches the 503 body.

## Data flow

`accept_exam_message`, in this order:

1. No query: `stages_not_enabled` (latch off), `empty_message`,
   `message_too_long` over 8,000 characters (`MAX_MESSAGE_CHARS`).
2. `SELECT phase ... FOR UPDATE` on the session row.
3. `require_stage_session(stages=(EXAM,), write=False)`, a new statement so it
   sees what a submit committed while the lock was waited for.
4. `session_closed`, then `session_frozen` (phase `SOLVING` or the attempt has a
   result), then `problem_withdrawn`, then `problem_already_practiced`.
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
3. First grade, told apart by the payload's missing `already_graded` (another
   submit may have finished since `ctx` was read): `stage_attempts.report` takes
   the payload's `topics` and `feedback`, only where it is still NULL, in its own
   commit. A failure is logged (`apollo_exam_report_not_stored`) and the grade is
   returned as it is.
4. Replay: the stored `report` is merged over the payload. Nothing is written and
   no XP is paid.

## Invariants & gotchas

- The lock is what makes a message racing a submit either part of the graded
  transcript or refused: the grading claim updates the same row.
- The session row is locked, never updated: a stale grading claim is recognised
  by its `updated_at`.
- A `SOLVING` phase refuses a message however old the claim is.
- Accepted gap: if the process dies, or the write fails, between the grade commit
  and the `report` UPDATE, every replay of that attempt has no `topics` or
  `feedback`. The same holds for a replay served before that UPDATE lands.
- Log lines carry ids, turn index and length, never the text.

## Env flags

`APOLLO_STAGES_TABLES_READY`. The course list is not read here.
