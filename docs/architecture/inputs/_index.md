---
doc: inputs/_index
description: Router for the whiteboard and speech inputs — what a work turn may contain, how Hoot reads it and where it is stored, how the browser gets speech-to-text, and how Hoot follows along live.
owns: []
related: []
last_verified: 2026-12-27
stub: false
---

# inputs — whiteboard and speech

A **work turn** is a chat question made with the whiteboard, the microphone, or
both: a sketch image, timed transcript segments and an ink timeline that share
one clock. The top-level package `inputs/` holds everything specific to it.

## Leaves
| Doc | One-liner · owns |
|---|---|
| [work-schema](work-schema.md) | the `work` request shape and its limits (+package markers) · `inputs/work/schema.py`, `limits.py`, `inputs/__init__.py`, `inputs/work/__init__.py` |
| [work-fuse](work-fuse.md) | speech and ink as one text timeline · `inputs/work/fuse.py` |
| [work-reading](work-reading.md) | the reading call and what it returns · `inputs/work/read.py`, `reading.py` |
| [work-prompts](work-prompts.md) | the two system prompts, the solver hint, the image order · `inputs/work/prompts.py`, `context.py` |
| [work-routes](work-routes.md) | `POST /work/read`: a sketch read into typed text, nothing stored · `inputs/work/routes.py` |
| [work-turn](work-turn.md) | the work branch of `/ask/stream`: order, errors, solver arguments · `inputs/work/turn.py` |
| [work-store](work-store.md) | reads and writes of `app.chat_message_work` · `inputs/work/store.py` |
| [speech](speech.md) | speech availability and the short-lived transcription secret · `inputs/speech/{__init__,routes,secret,limits}.py` |
| [live-routes](live-routes.md) | `POST /live/observe`: request, limits, the one event it answers · `inputs/live/{__init__,routes,schema,limits}.py` |
| [live-observe](live-observe.md) | what Hoot says while the student works, and when · `inputs/live/{observe,prompts}.py` |
| [limiter](limiter.md) | requests per student, per process · `inputs/limiter.py` |
| [validation](validation.md) | 422 bodies that do not repeat student work · `inputs/validation.py` |

## Cross-cutting invariants
- **Raw audio is never stored and nothing here accepts it.** Speech arrives as text;
  the browser sends audio straight to the transcription provider.
- **A student's drawing, transcript and reading are the student's own**: only the
  chat's owner reads them back. Teachers and the AI-use report do not.
- **Work that cannot be read is not answered**, and scope and citation rules apply to a
  work turn as to a typed one.
- **Live following states no course fact, gives no solution and stores nothing.**
- Never log a question, transcript, ink, data URL or database parameter: log the
  exception class only.
- The wire contract is pinned by `tests/inputs/fixtures/contract/`, which must
  stay identical to `tests/fixtures/contract/` in `ai-ta-student-ui`. One file is
  only there: `work.sketch-too-large.json` is over this repository's 1 MB file
  limit, so `tests/inputs/test_limits.py` builds the same case in memory.

## Full-stack test server
`tests/e2e_server/app.py` is the real app for the full-stack specs of
`ai-ta-student-ui`. Sign-in, retrieval and every model call are scripted; membership,
chats and stored work run on the local Supabase database. No key is needed.

```bash
supabase db start && supabase db reset --local    # pinned CLI, port 57322
uvicorn tests.e2e_server.app:app --port 8010
```

It also serves `POST /auth/v1/token` (any email signs in, as a student of one course),
so the UI's Supabase URL is the same address, and `GET /e2e/model-requests` returns
what the models were sent. It is not part of CI.

## Related domains
[chats/_index](../chats/_index.md) (the turns this hangs off),
[database/models](../database/models.md),
[database/supabase-migrations](../database/supabase-migrations.md).
