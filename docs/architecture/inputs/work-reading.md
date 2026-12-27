---
doc: inputs/work-reading
description: The one model call that reads a sketch, photos and timeline, the Reading it returns, and the search text made from it.
owns:
  - inputs/work/read.py
  - inputs/work/reading.py
related:
  - inputs/work-fuse
  - inputs/work-prompts
  - inputs/work-store
  - apollo/stages/structured-llm
  - platform/config-model-pins
last_verified: 2026-12-27
stub: false
---

# inputs/work-reading — what Hoot read

Vision models tend to repair a mistake while reading it. So the work is first read
by a call told to copy mistakes; the student sees that reading and can correct it,
and the tutor gets it together with the images.

## Interface

- `await read_work(work, photos, fused_lines, *, system=READING_PROMPT) -> Reading` —
  one `call_structured(purpose="work_reader")` in a thread, with one SDK retry. Sends
  the timeline, the ink colour names and `work_images`. `photos` are data URLs.
  [work-routes](work-routes.md) passes `TYPED_READING_PROMPT` as `system`.
- `UnreadableWorkError` — the call failed (`call_failed` is true), or the model
  answered `readable: false`.
  **The turn must then not be answered**: Hoot never replies as if it had seen the work.
- `Reading` — `summary`, `lines` (`text`, `confidence` high or low), `diagram`,
  `conflicts`, `topics`, `readable`. `interpretation()` keeps the first four: that is
  what is shown, stored and put in the tutor's hint.
- `corrected_reading(confirmed)` — a `Reading` from the student's correction, used
  instead of the call. All its lines are high confidence: the student wrote them.
- `retrieval_query(question, reading)` — 300 characters of the question and 300 of
  the topics, because a long transcript matches nothing in full-text search. Without
  topics, as in a corrected reading, the summary is used.

## Invariants & gotchas

- The colour names come from all the ink, not from the trimmed timeline. A model
  guesses names from pixels unreliably.
- `Reading` is also the strict JSON schema sent to the provider: every field is
  required and extra keys are forbidden. A field with a default would break it.
- Log a failure with `error_label`. The chained exception can quote the student.

## Related

[work-prompts](work-prompts.md), [work-fuse](work-fuse.md), [work-store](work-store.md),
[structured-llm](../apollo/stages/structured-llm.md),
[config-model-pins](../platform/config-model-pins.md).
