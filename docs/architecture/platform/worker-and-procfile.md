---
doc: platform/worker-and-procfile
description: Procfile + teacher_upload_worker.py — the Railway two-process split (web API vs background worker for upload ingestion and problem authoring)
owns:
  - teacher_upload_worker.py
  - Procfile
related:
  - platform/http-server
  - knowledge/teacher-weekly
  - apollo/stages/authoring/pipeline
last_verified: 2026-12-24
stub: false
---

# platform/worker-and-procfile — the two-process split

Railway runs two processes from one image; this doc owns the wiring, not the
ingestion logic.

## Interface

- `Procfile` declares:
  - `web: uvicorn server:app --host 0.0.0.0 --port ${PORT:-8000} --workers
    ${WEB_CONCURRENCY:-4}` — the API, now multiple worker processes (default 4;
    tunable via `WEB_CONCURRENCY`), each its own event loop — one hung
    synchronous call inside a request handler no longer freezes every
    concurrent Apollo turn on the replica (2026-08-04, `perf/apollo-event-loop-concurrency`).
  - `worker: python -m teacher_upload_worker` — the ingestion drainer, which also
    writes Apollo problems for courses with authoring on.
- `teacher_upload_worker.py::main()` — constructs a `TeacherWeeklyStorage()`.
  With no course on for authoring (stages latch, stages list and authoring list)
  it calls `run_upload_worker_loop()` and imports no Apollo code. Otherwise it
  alternates `process_next_upload_job` and one authoring job bounded by
  `job_time_limit()`, each in its own `try`, and sleeps only when both did
  nothing. Root logging is configured at import.

## Data flow

The API answers questions and enqueues teacher uploads off the request path
(`POST /teacher/upload` in `http-server`); the worker process drains that queue
by looping in `TeacherWeeklyStorage.run_upload_worker_loop()` (OCR + index),
owned by `knowledge/teacher-weekly`. Authoring jobs come from
`internal.problem_authoring_jobs` (`apollo/stages/authoring/pipeline`).

## Invariants & gotchas

- The two processes share the image but not the request lifecycle — ingestion
  never blocks `/ask`.
- Which loop runs is decided at start: **a changed authoring list needs a worker
  restart**.
- One process does both, so an upload can wait behind an authoring job (minutes;
  over 20 in the worst case).
- This is a thin entrypoint only: the actual OCR/index loop belongs to
  `knowledge/teacher-weekly`. The dormant upload-triggered Apollo provisioning
  worker was removed (cleanup T-F).

## Related

`http-server` (the enqueue side), `knowledge/teacher-weekly` (the loop body).
