---
doc: chats/routes
description: The /chats HTTP router — owner-scoped sync endpoints bridging to async CRUD.
owns:
  - chats/routes.py
related:
  - chats/service
  - platform/http-server
  - platform/auth
  - database/models
  - inputs/work-store
last_verified: 2026-12-26
stub: false
---

# chats/routes — the /chats HTTP router

An `APIRouter` mounted in server.py. Sync endpoints bridge to async via
`database.session.run_async`, owner-scoped via `auth.resolve_auth_context`.

## Interface

- `GET /chats` — `list_chats`: sessions for the user (title preview + turn_count),
  optionally filtered by `search_space_id`.
- `GET /chats/{chat_id}` — `get_chat`: full transcript (404 on miss).
- `GET /chats/{chat_id}/turns/{turn_id}/sketch` — `get_turn_sketch`: the turn's
  drawing as `image/png`. 404 for another user's chat, an unknown turn, or a turn
  without a drawing.
- `POST /chats/{chat_id}` — `save_chat`: **DESTRUCTIVE upsert** — lock the session
  `FOR UPDATE`, DELETE all `ChatMessage` rows, re-append each payload turn, then
  `refresh_memory_summary`. 400 on `search_space_id` mismatch / missing for new chats.
- `DELETE /chats/{chat_id}` — `delete_chat` (204).
- `_coerce_search_space_id` helper.

## Invariants & gotchas

- Uses `get_async_session` (NOT `get_db_session`) — **not RLS-enforced**;
  authorization is app-layer owner-scoping (every query filters `user_id` +
  `course_id`).
- `save_chat` re-appends turns via `chats/service.append_turn` (attachments
  forwarded; keywords/citations are not re-imported). Deleting the messages also
  deletes their drawings and transcripts by cascade.

## Related

`chats/service`, `platform/http-server` (mount), `platform/auth`,
`database/models`.
