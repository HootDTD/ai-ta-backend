---
doc: inputs/work-store
description: The only code that reads or writes app.chat_message_work, the drawing and transcript of a chat turn.
owns:
  - inputs/work/store.py
related:
  - inputs/work-schema
  - inputs/work-turn
  - chats/service
  - chats/routes
  - database/models
  - database/supabase-migrations
last_verified: 2026-12-26
stub: false
---

# inputs/work-store — drawings and transcripts beside the chat

One `ChatMessageWork` row per work turn, keyed by its user `ChatMessage`: segments,
ink timeline, sketch PNG with its size, and Hoot's reading.

## Interface

- `save_work(db, *, message, work, reading)` — adds the row and flushes. `message`
  must be flushed (its id is the key) and come from `append_turn`, which is what
  checks ownership. Opens no savepoint: a caller that wants the turn to survive a
  failed insert wraps the call.
- `work_for_chat(db, *, chat_session_id, user_id, course_id) -> dict[int, dict]` —
  by message id: `{speech, ink, sketch: {width, height} | None, reading}`.
- `latest_reading(db, *, chat_session_id, user_id, course_id) -> dict | None` — the
  reading of the chat's **last user turn**, `None` when that turn had no work. Call
  it before appending the new user turn.
- `sketch_png(db, *, chat_id, turn_id, user_id) -> bytes | None`.

## Invariants & gotchas

- Callers use `get_async_session`, which bypasses row security, so every read joins
  the parent `ChatSession` and filters by owner. The table's policies are the backstop.
- **Reads tolerate a missing table.** Each runs in a savepoint; on SQLSTATE `42P01`
  only, it logs the class and answers "no work", so chats keep loading on a database
  without migration `20261226120000`. Every other error propagates. Writes do not
  tolerate it.
- `sketch_png` is a deferred column: `work_for_chat` never loads the image, and only
  the sketch endpoint selects it.
- Rows are immutable and leave by cascade with their message, chat or course.
  **`POST /chats/{chat_id}` (`save_chat`) deletes and re-appends every message, so it
  drops the chat's work.** No current page calls it.

## Related

[work-schema](work-schema.md), [work-turn](work-turn.md) (the writer), [chats/service](../chats/service.md) and
[chats/routes](../chats/routes.md) (consumers), [database/models](../database/models.md),
[database/supabase-migrations](../database/supabase-migrations.md) (DDL authority).
