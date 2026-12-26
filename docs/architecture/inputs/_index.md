---
doc: inputs/_index
description: Router for the whiteboard and speech inputs — what a work turn may contain and where it is stored.
owns: []
related: []
last_verified: 2026-12-26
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
| [work-store](work-store.md) | reads and writes of `app.chat_message_work` · `inputs/work/store.py` |

## Cross-cutting invariants
- **Raw audio is never stored and nothing here accepts it.** Speech arrives as text.
- **A student's drawing, transcript and reading are the student's own**: only the
  chat's owner reads them back. Teachers and the AI-use report do not.
- Never log a question, transcript, ink, data URL or database parameter: log the
  exception class only.
- The wire contract is pinned by `tests/inputs/fixtures/contract/`, which must
  stay identical to `tests/fixtures/contract/` in `ai-ta-student-ui`. One file is
  only there: `work.sketch-too-large.json` is over this repository's 1 MB file
  limit, so `tests/inputs/test_limits.py` builds the same case in memory.

## Related domains
[chats/_index](../chats/_index.md) (the turns this hangs off),
[database/models](../database/models.md),
[database/supabase-migrations](../database/supabase-migrations.md).
