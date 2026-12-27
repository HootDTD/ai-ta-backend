---
doc: inputs/work-turn
description: A work turn inside /ask/stream — read before it is stored, stored before it is answered, with fixed error texts.
owns:
  - inputs/work/turn.py
related:
  - inputs/work-reading
  - inputs/work-prompts
  - inputs/work-store
  - platform/http-server
  - rag-pipeline/main-ai
last_verified: 2026-12-26
stub: false
---

# inputs/work-turn — the work branch of /ask/stream

`post_ask_stream` in `server.py` drives the sequence; this module holds what is
specific to work.

## Interface

- `await read_turn(question, work, photos) -> WorkTurn` — checks the photos, fuses the
  timeline, then uses the student's confirmed reading or calls `read_work`.
- `WorkTurn` — `content` (stored text; `[sketched question]` when nothing was typed),
  `query` (short search text), `solver_arguments(memory_context)` (hint, system
  prompt and images for `solve_with_bundle_stream`).
- `await save_turn(db, *, message, turn) -> bool` — stores the work in a savepoint.
- `error_event(error) -> {code, message}` — the `error` event of a work turn.

## Data flow

1. `status understanding`, then `read_turn`. A failure ends the stream with **nothing
   stored**, so the page can put the draft back.
2. `_load_memory_and_append_work_turn` stores the user turn and its work in one
   transaction. When only the work cannot be stored, the turn is kept and `saved` is false.
3. `interpretation` (the reading plus `saved`).
4. Router, retrieval, parsing and scoring run on `query`. The full question, memory,
   timeline and reading reach the solver only in its hint.
5. Answer formatting, scope check, citations and the assistant turn are those of a
   typed turn.

## Invariants & gotchas

- **`interpretation` is sent if and only if the user turn was stored.** An `error`
  before it means nothing was.
- An error text is fixed per code and begins `[error] `. After step 3 the same text is
  the assistant turn. The exception reaches neither the student nor the chat.
- No answer from the solver is `pipeline_failed`: the blocking solve would answer
  without having seen the work.
- Photos must be PNG, JPEG, WebP or GIF data URLs, so no remote URL reaches the
  provider. They are not written to disk or transcribed.
- The next turn of the chat, typed or not, gets the stored reading appended to its memory.
- As on typed turns, `query` lands in `debug/miniresponses.json` and in the routing
  telemetry row, and `QA_DEBUG`, `AI_TA_DEBUG` or `TRACE_IO` dump the whole prompt,
  hint included. Never set those on a server with students.

## Related

[work-reading](work-reading.md), [work-prompts](work-prompts.md),
[work-store](work-store.md), [http-server](../platform/http-server.md),
[main-ai](../rag-pipeline/main-ai.md).
