---
doc: apollo/stages/practice/routes
description: The practice turn API (JSON and SSE), the order one turn runs in, and what a practice session adds to the session snapshot.
owns:
  - apollo/stages/practice/routes.py
  - apollo/stages/practice/turn.py
  - apollo/stages/practice/stream.py
  - apollo/stages/practice/snapshot.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/turn-store
  - apollo/stages/practice/engine
  - apollo/stages/practice/tutor
  - apollo/stages/practice/sources-and-leaks
  - apollo/stages/guards
  - apollo/stages/errors
  - apollo/conversation/handlers/chat-stream
last_verified: 2026-12-25
stub: false
---

# apollo/stages/practice/routes

## Interface

- `POST /apollo/sessions/{id}/practice/turn` and `/practice/turn/stream`, body
  `{action: open|answer|hint|more_help|retry, message?, rev}`. Guards:
  `require_session_owner`, then `require_stage_session(stages=PRACTICE_STAGES,
  write=True)`; for the stream both run before the 200.
- Response: `{reply: {id, content, citations}, practice, recap?}`; `recap` only
  on the turn that finishes the problem. Each `practice.steps` item is
  `{index, name, status, misses}`; `misses` is the tries charged on the step.
- A failed model call is 503 `tutor_unavailable` with `student_message:
  {id, turn_index}` (never the text), or null when nothing was stored.
- SSE events: `received {session_id}`, `working {stage:
  checking|sources|writing|verifying, message}`, `reply {reply}`,
  `complete {payload}` (the JSON body), or `error {status, body, message}`.
- `async turn.run_turn(db, *, context, action, message, rev, emit) -> dict`:
  the turn itself. It reports progress only through `emit(event, data)`.
- `stream.stream_turn(*, request, open_session, context, action, message, rev)`:
  the frames of one turn.
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  extra session-snapshot keys; `stages/snapshot` calls it. `practice` (built from
  the attempt's own messages), plus `recap` once `practice_completed_at` is set.
  Read-only; never loads the step script, so a finished recap outlives a changed
  or removed script.

## Data flow of a turn

1. `answer` only: NUL and unpaired surrogates are dropped from the message first
   (Postgres refuses them), then `empty_message`, `message_too_long` (over 8,000
   characters).
2. A stage outside `practice.SERVED_STAGES` is `stage_not_available`.
3. `open` on an opened attempt returns the stored opening: no claim, no model
   call.
4. Load the usable script (skipped once finished): none (missing, unusable,
   stale or invalid) is `step_script_unavailable`, opened or not; a usable one
   with another `script_sha` than an opened attempt's is `step_script_changed`.
5. [`accept_turn`](turn-store.md), then `received`. `retry` runs as an `answer`
   of the pending row's text.
6. History, then for an `answer` only `read_message` and the judge if
   `needs_judge`; `hint` and `more_help` store no student row and go straight to
   `decide`. Then one info line per numeric check (`apollo_practice_numeric`:
   student message id, code's reading, the judge's verdict, the cell; no text and
   no value).
7. Unless declined, the sources of the step the reply is about. Walkthrough and
   Guided: the one in play after the transition, or the closed one when none is
   left, looked up once and kept in the state. Coached: looked up only for the
   step a hint names; otherwise what is stored for the matched step is re-read,
   or there are none. The sources functions get the context with the
   transition's stage.
8. `write_reply` (some turns are worded by code, with no call), then
   `finish_turn` with `transition.stage`, and `step` (1-based) and `action` on
   the reply row. A turn that completes the problem, `more_help` included, pays
   and returns the recap.
9. After the commit: `reply`, the top-up request (listed course, completion
   only), the recap's readiness, `complete`.

## Invariants & gotchas

- No transaction is open at any model call.
- Any failure or cancellation between accept and finish calls `release_turn`
  under `asyncio.shield`.
- After the commit nothing raises: `practice` is built from what was stored, the
  top-up and the recap read are each caught. A failed readiness read sends
  `next.ready: true`; the picker then says if it is not.
- History is the attempt's rows from the reply that entered the step in play,
  without the turn's own message; in Coached, and on the turn that drops out of
  it, the last `tutor.COACHED_HISTORY` rows. `TurnContext.attempt_text` is every
  student message of the attempt.
- A Coached reply row has `step: null` unless the step is done or has had a hint:
  the snapshot sends it to the browser.
- The stage comes from the claim, then from the transition. `context.stage` was
  read before the claim and is the old one on a drop.
- A failed `hint` or `more_help` spends nothing: state and stage are stored only
  by `finish_turn`.
- `stream.py` is the only practice file that imports `handlers/chat_stream`
  (frames, error rendering, task set, session opener in `routes.py`), which loads
  SymPy. `turn.py` must not import either; `test_import_boundary.py` checks it.
- The stream's turn runs on a detached task with its own session, so a dropped
  connection finishes server-side. One `reply` after the commit, one terminal
  frame.
- A failed stream turn logs `apollo_practice_stream_turn_failed attempt_id,
  error (class), kind` (`error_label`, shared with the teaching routes). The
  traceback is dropped when a `StructuredLLMError` is
  in the chain: its detail and the provider's text can repeat the student's
  message. The JSON route answers 503 and logs no such text.
- One 45 s deadline covers all of a turn's model calls.

## Env flags

`APOLLO_STAGES_TABLES_READY` (routes answer `stages_not_enabled` without it);
`APOLLO_STAGES_COURSE_IDS` (top-up request only).
