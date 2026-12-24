---
doc: apollo/stages/exam/routes
description: The Exam (stage 5), its router and what it adds to the session snapshot, stubs today.
owns:
  - apollo/stages/exam/routes.py
  - apollo/stages/exam/snapshot.py
  - apollo/stages/exam/submit.py
related:
  - apollo/stages/exam/_index
  - apollo/conversation/routing/router
  - apollo/stages/errors
last_verified: 2026-12-24
stub: false
---

# apollo/stages/exam/routes

## Interface

- `routes.router`: an `APIRouter` with no routes, included once in
  `apollo/api.py`, so routes added here are served under `/apollo`.
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  extra session-snapshot keys. Returns `{}` and nothing calls it yet.
- `async handle_exam_done(db, *, neo, session_id, user_id, ctx) -> dict`: what
  the done route will run for a stage 5 session. Raises
  `StageNotAvailableError` today. The done route does not call it yet.

## Env flags

None.
