---
doc: apollo/stages/practice/routes
description: The practice stages (1 Walkthrough, 2 Guided, 3 Coached), its router and what it adds to the session snapshot, stubs today.
owns:
  - apollo/stages/practice/routes.py
  - apollo/stages/practice/snapshot.py
related:
  - apollo/stages/practice/_index
  - apollo/conversation/routing/router
  - apollo/stages/errors
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/routes

## Interface

- `routes.router`: an `APIRouter` with no routes, included once in
  `apollo/api.py`, so routes added here are served under `/apollo`.
- `async snapshot.build(db, *, session, attempt, stage_row, messages) -> dict`:
  extra session-snapshot keys. Returns `{}`; `stages/snapshot` calls it.

## Env flags

None.
