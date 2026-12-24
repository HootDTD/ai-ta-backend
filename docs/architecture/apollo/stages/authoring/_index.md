---
doc: apollo/stages/authoring/_index
description: Router for model-written problems (queue, spend ledger, top-up and what writes and checks them).
owns:
  - apollo/stages/authoring/__init__.py
related:
  - apollo/stages/_index
  - apollo/stages/topup
  - apollo/persistence/stage-models
last_verified: 2026-12-24
stub: false
---

# apollo / stages / authoring

**Parent router:** [`stages/_index`](../_index.md).

New problems for a course, written by a direct model call in the background.
The old generator in `apollo/provisioning/problem_generation` is not used,
imported or copied.

## Cross-cutting invariants

- **No student waits for writing.** Code a student request reaches may enqueue
  a job and nothing else: no model call, no SymPy.
- **Service-only data.** `internal.problem_authoring_jobs` is read and written
  on owner sessions (`get_async_session`), never on the request's session.
