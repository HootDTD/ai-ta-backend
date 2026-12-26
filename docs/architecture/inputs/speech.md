---
doc: inputs/speech
description: GET /speech/status and POST /speech/token — whether speech-to-text is available, and the short-lived secret the browser opens a transcription session with.
owns:
  - inputs/speech/__init__.py
  - inputs/speech/routes.py
  - inputs/speech/secret.py
  - inputs/speech/limits.py
related:
  - inputs/limiter
  - inputs/validation
  - platform/http-server
  - platform/auth
last_verified: 2026-12-26
stub: false
---

# inputs/speech — the transcription secret

Audio goes from the browser straight to OpenAI. It never reaches this server; the text
comes back later as the `speech` of a [work turn](work-schema.md).

## Interface

- `create_speech_router(require_course_membership)` — `server.py` passes its own check,
  so `inputs` never imports `server`.
- `GET /speech/status` → `{"available": bool}`. Any signed-in user.
- `POST /speech/token` with `{"search_space_id", "notice"}` → `{"token", "expires_at"}`,
  `Cache-Control: no-store`. Refusals, in the order they are checked:

| Status | `detail` | When |
|---|---|---|
| 401 | — | no valid bearer token |
| 403 | `Forbidden for this course` | not a course member (students auto-enroll as on `/ask`) |
| 403 | `notice_required` | `notice` is not `NOTICE_VERSION` |
| 503 | `speech_unavailable` | no key, or the provider failed |
| 429 | `rate_limited` | over 20 tokens per student in 10 minutes (`limits.token_window`) |

- `mint_transcription_secret(safety_id)` — the provider call. Also run live by
  `scripts/check_input_models.py`.

## Invariants & gotchas

- **`TRANSCRIPTION_SESSION` is a constant and a privacy decision**: 24 kHz PCM,
  `gpt-live-transcribe`, English, no noise reduction or turn detection. Nothing that
  identifies a speaker or infers emotion is enabled, and no keyword list is sent.
- The secret opens sessions for 60 seconds, but may open several, and the browser can
  change their configuration. Only the provider project's spending limit bounds the cost.
- Handlers stay sync `def`: auth, membership and the provider call all block.
- The call uses `httpx`, because the shared conftest replaces the `openai` module.
- The provider gets a SHA-256 of the user id as its safety identifier, never the id.
- A provider failure is logged by class and frames only. Its message can quote the key.
- An admitted request counts even if the provider then fails.
- `NOTICE_VERSION` checks which notice the page showed. It is not a consent record.
- The model id and configuration are unverified until someone runs the script with a key.

## Env flags

`OPENAI_SPEECH_API_KEY`, else `OPENAI_API_KEY`, for both availability and minting. The
second is required at startup, so speech is on wherever the backend runs. A key from a
separate OpenAI project with a limit gives speech its own cap.

## Related

[limiter](limiter.md), [validation](validation.md) (422 bodies),
[http-server](../platform/http-server.md), [auth](../platform/auth.md).
