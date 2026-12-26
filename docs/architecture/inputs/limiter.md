---
doc: inputs/limiter
description: The in-process sliding-window limit on the input endpoints that spend the provider key.
owns:
  - inputs/limiter.py
related:
  - inputs/speech
  - inputs/live-routes
  - platform/worker-and-procfile
last_verified: 2026-12-26
stub: false
---

# inputs/limiter — requests per student

## Interface

- `SlidingWindow(count, window_s, clock=time.monotonic)`; `admit(key) -> bool` — true
  and counted when `key` has had fewer than `count` admissions in the last `window_s`
  seconds. A refusal is not counted, so asking again does not lengthen the wait.

## Invariants & gotchas

- **A courtesy limit, not a spending cap.** Each web process counts on its own and
  the `Procfile` runs four, so a student gets between `count` and four times that. A
  restart forgets everything. The provider project's spending limit is the real cap.
- Sync handlers run in a thread pool, so `admit` holds a lock while it decides.
- A key is dropped when its last admission expires, so memory follows recent use.
- Nothing else in the API is rate limited.

## Related

[speech](speech.md), [live-routes](live-routes.md), [worker-and-procfile](../platform/worker-and-procfile.md).
