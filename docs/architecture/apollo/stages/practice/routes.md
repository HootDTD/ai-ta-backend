---
doc: apollo/stages/practice/routes
description: The practice stages (1 Walkthrough, 2 Guided, 3 Coached), its router (still empty) and what it adds to the session snapshot.
owns:
  - apollo/stages/practice/routes.py
  - apollo/stages/practice/snapshot.py
related:
  - apollo/stages/practice/_index
  - apollo/conversation/routing/router
  - apollo/stages/errors
  - apollo/stages/practice/turn-store
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/routes

## Interface

- `routes.router`: an `APIRouter` with no routes, included once in
  `apollo/api.py`, so routes added here are served under `/apollo`.
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  extra session-snapshot keys; `stages/snapshot` calls it. `practice` (the turn
  API's object, built from the attempt's own messages), plus `recap` once
  `practice_completed_at` is set. Read-only; never loads the step script, so a
  finished recap outlives a changed or removed script.

## Env flags

None.
