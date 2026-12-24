---
doc: apollo/stages/authoring/pipeline
description: One model-written problem from brief to verdict, the single-transaction insert and the worker's job step.
owns:
  - apollo/stages/authoring/pipeline.py
  - apollo/stages/authoring/worker.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/authoring/queue
  - apollo/stages/authoring/writer
  - apollo/stages/authoring/checks
  - platform/worker-and-procfile
last_verified: 2026-12-24
stub: false
---

# apollo/stages/authoring — pipeline and worker

## Interface

- `author_problem(brief, *, difficulty, code, excerpts=(), on_charge, client=None)
  -> Authored | Discard`. No database, so the model comparison can use it.
  `Authored(payload, stored, draft, charges, checks)`; `Discard(check, reason)`
  with `check_class`. Raises `AuthoringOutage(kind)`.
- `insert_problem(db, job, authored) -> int | None` on an owner session: commits
  the `generated` tier-2 problem, its `usable` script and the job's completion,
  or rolls all of it back and returns `None` when the job is no longer held.
- `worker.process_next_authoring_job(*, lease_owner, session_factory, client=None)
  -> bool` and `worker.job_time_limit()` (worst-case call seconds plus 300).

## Data flow

Worker: listed and enabled courses, then claim, `block_reason` (defer), brief and
excerpts (queried by the concept's name, description and symbol meanings), close
the session, `author_problem`, then insert, discard or `retry_or_fail`.

Pipeline: write, format, numbers, near-copy, cold solve, leak.

## Invariants & gotchas

- **One repair**, only for a repairable failure of format or numbers, or an
  unreadable writer reply (`invalid_json`, `schema_mismatch`; no previous draft).
  A repair call that fails is a `format` discard. `truncated` and `refusal`
  discard at once.
- A timeout, lost connection, rate limit or rejected request is an outage, never
  a discard. The leak check is the exception: a failed judge discards.
- `on_charge` gets every call as soon as its step returns or raises. What it
  raises stops the run. The worker commits each charge at once and raises
  `LeaseLost` when the job was reclaimed or the course retired.
- The fingerprint is taken **after** `refresh`: JSONB returns a given such as
  1e16 as an integer, which would make a new script stale.
- The lease is `job_time_limit()` plus 120 s. A call still running in a thread
  after the worker abandons a job can bill without reaching the ledger.
- An unexpected exception leaves the job claimed; it runs again when the lease
  expires, up to `jobs.MAX_ATTEMPTS`.
- Problem code is `stages_<job id>`; `provenance` holds the writer's model and
  effort, the check summary and the job id.
