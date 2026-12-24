---
doc: apollo/stages/authoring/queue
description: The authoring job queue (lease, skip-locked claim, guarded updates) and the daily spend cap and concept pause.
owns:
  - apollo/stages/authoring/jobs.py
  - apollo/stages/authoring/spend.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/topup
  - apollo/persistence/stage-models
last_verified: 2026-12-24
stub: false
---

# apollo/stages/authoring — queue and spend

## Interface

`jobs.py` takes an owner session; the caller commits except after `claim_next`.

- `enqueue(db, *, course_id, concept_id, difficulty, slots) -> int`: one
  `problem` job per slot `0..slots-1`; returns how many were not already open.
- `claim_next(db, *, course_ids, lease_owner, lease, now=None) -> ClaimedJob | None`:
  oldest due job (queued, or processing with an expired lease) of the listed
  courses, `FOR UPDATE SKIP LOCKED`. Commits.
- `complete`, `discard`, `retry_or_fail`, `defer`: apply only while the caller's
  owner still holds the job; return whether it did. `discard_class(check)` is
  `format` for the format check and `correctness` for the other four.
- `add_usage(db, job, *, tokens_in, tokens_out, cost_usd, model) -> bool`.
- `fail_open_jobs(db, *, course_id, error) -> int`: for retiring a course.

`spend.py`: `block_reason(db, job, now)` gives `daily_cap`, `concept_paused` or
`None`; also `worst_case_call_usd(purpose)`, `worst_case_job() -> (usd, seconds)`,
`spent_today`, `next_utc_midnight`.

## Invariants & gotchas

- The enqueue has **no conflict target**: one with bind parameters stops matching
  the partial unique index under generic plans.
- `MAX_ATTEMPTS = 3`. An error requeues with a doubling delay; a lease that
  expires on the last attempt fails the job (`lease_expired`).
- `defer` gives back the attempt it counted and is not a discard.
- `add_usage` is guarded by id only: money spent is recorded after a lost lease.
  It returns whether the owner still holds the job.
- A day is a UTC day, and spend is counted on jobs **updated** that day, so a
  retried job's earlier cost counts again (errs on the safe side).
- The cap reserves a full job (two writer calls, one of each paid check, all from
  `STAGE_CALLS` at call time) for this job and every other live one of the course.
- The concept pauses when its last three completed-or-discarded jobs of the day
  were all discarded, whatever the check. Failed and deferred jobs are ignored.
- A request reaches `jobs.py` through the top-up: it must not import a model
  caller or SymPy.

## Env flags

`APOLLO_STAGES_AUTHORING_DAILY_USD_CAP` (USD per course per day, default 5.00).
