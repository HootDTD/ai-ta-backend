# Whiteboard and speech inputs: backend run log

**Date:** 2026-12-26 · **Branch:** `claude/adoring-fermat-bkapm9`, into `staging`
**Plan:** `ai-ta-student-ui/docs/_archive/plans/2026-12-26-input-modes-port-plan.md`, backend track

## What a person must do

1. Apply `supabase/migrations/20261226120000_chat_message_work.sql` (additive) to the staging
   database **before** this pull request merges, and to production before promotion. Without it
   typed chats work, and a work turn is answered but its drawing and transcript are not stored.
2. Merge the backend before the student UI.
3. On staging, run `python scripts/check_input_models.py`. No prompt, model id or transcription
   session here has met the real provider.
4. Optional: set `OPENAI_SPEECH_API_KEY` to a key of an OpenAI project with a spending limit.
   Without it speech uses `OPENAI_API_KEY`. Live following always uses `OPENAI_API_KEY`.

There is no feature flag: the inputs are on wherever this is deployed.

## A defect found on the way, already on staging

`ChatMessage.tool_inputs=None` was written as JSON `null`, which the CHECK
`chat_messages__tool_inputs__object_check` of the migrated schema refuses. On a database built from
`supabase/migrations/` every chat turn failed to store, typed ones too. The full-stack server found
it; the older chat tests run on `create_all`, which has no CHECKs. Fixed in `database/models.py`
with a test on the migrated chain. Whether the deployed staging database has the CHECK was not
looked at.

## What ran

| Check | Result |
|---|---|
| ruff check and format, 49 added files | clean |
| mypy, 24 added files | clean |
| ruff, mypy on modified files (advisory in CI) | 298 findings, 38 errors: legacy |
| `pytest -m "not integration" -n auto` | 7846 passed, 26 skipped |
| `pytest --cov` (all, containers) | 8686 passed, 26 skipped |
| `diff-cover --fail-under=95` against staging | 99% |
| docs ownership, size, `last_verified` | 0 errors, 37 soft size warnings |
| migration drift | valid |
| `supabase db start`, `supabase db reset --local` (CLI 2.109.0) | all 12 migrations applied from empty |
| contract fixtures against the UI copy | same, except `work.sketch-too-large.json`, which is only in the UI |
| `tests/e2e_server` driven over HTTP | sign-in, speech token, a work turn, a follow-up that remembers it, chat reload, sketch for its owner (200) and for another student (404), Live hint and quiet |

## What did not run

- `node scripts/db/reset-local.mjs`: it starts every Supabase service, and four of the images could
  not be downloaded here. The database part ran, as above; the CI job runs the script itself.
- `scripts/check_input_models.py`, and any call to a real model or transcription service: no key.
- The student UI in a browser against `tests/e2e_server`: that belongs to the UI track.
