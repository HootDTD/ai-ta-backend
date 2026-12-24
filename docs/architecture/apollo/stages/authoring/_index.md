---
doc: apollo/stages/authoring/_index
description: Router for model-written problems (queue, spend ledger, top-up and what writes and checks them).
owns:
  - apollo/stages/authoring/__init__.py
related:
  - apollo/stages/_index
  - apollo/stages/topup
  - apollo/stages/authoring/queue
  - apollo/stages/authoring/writer
  - apollo/stages/authoring/checks
  - apollo/stages/authoring/pipeline
  - apollo/stages/authoring/pull
  - apollo/stages/authoring/compare
  - apollo/persistence/stage-models
last_verified: 2026-12-24
stub: false
---

# apollo / stages / authoring

**Parent router:** [`stages/_index`](../_index.md).

New problems for a course, written by a direct model call in the background.
The old generator in `apollo/provisioning/problem_generation` is not used,
imported or copied.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [queue](queue.md) | Job queue, lease and claim; daily spend cap and concept pause | `jobs.py`, `spend.py` |
| [writer](writer.md) | Reply format, paid-call record and the one `problem_writer` call | `problem_draft.py`, `paid.py`, `writer.py` |
| [checks](checks.md) | The five checks: format, numbers, near-copy, blind solve, answer leak | `checks.py` |
| [pipeline](pipeline.md) | Brief to verdict, the one-transaction insert and the worker job step | `pipeline.py`, `worker.py` |
| [pull](pull.md) | Pull, restore, retire a course; the operator CLI's preflight and listings | `pull.py`, `preflight.py` |
| [compare](compare.md) | The writer model comparison and its dollar limit | `compare.py` |
| [../topup](../topup.md) | The request-path top-up | `topup.py`, `apollo/stages/topup_hook.py` |

## Cross-cutting invariants

- **No student waits for writing.** Code a student request reaches may enqueue
  a job and nothing else: no model call, no SymPy.
- **Service-only data.** `internal.problem_authoring_jobs` is read and written
  on owner sessions (`get_async_session`), never on the request's session.
