---
doc: rag-pipeline/streaming
description: The SSE frame of /ask/stream and /live/observe, and JsonStringFieldStreamer — incremental extraction of one top-level JSON string field.
owns:
  - ai/streaming.py
related:
  - rag-pipeline/main-ai
  - platform/http-server
  - inputs/live-routes
last_verified: 2026-12-26
stub: false
---

# streaming — incremental JSON string-field streamer

## Interface

- `sse_event(event, data) -> str` — one SSE frame. Used by `server.py` (as `_sse_event`)
  and `inputs/live/routes.py`; Apollo has its own (`apollo/handlers/chat_stream.py`).
- `class JsonStringFieldStreamer(field="steps")` with `feed(chunk) -> str`
  (decoded delta) and a `complete` flag. Imported lazily by
  `main_ai.solve_with_bundle_stream` to stream the solver's `steps` prose out of
  a JSON-mode Responses stream before the full object arrives.

## Invariants & gotchas

- Handles only a **single top-level string field** (no nested search).
- Decodes standard JSON escapes and **never emits a partial escape sequence that
  straddles a chunk boundary** (buffers the tail); split `\uXXXX` surrogate pairs
  are held until both halves arrive, and lone/doubled surrogates self-heal to the
  replacement character.
- The streamer is consumed only within the `/ask/stream` SSE path.

## Related

`main-ai` (sole consumer of the streamer).
