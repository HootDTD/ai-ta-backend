---
doc: inputs/work-prompts
description: The reading and work-tutor system prompts, and the hint and image order that carry a work turn to the solver.
owns:
  - inputs/work/prompts.py
  - inputs/work/context.py
related:
  - inputs/work-reading
  - inputs/work-fuse
  - rag-pipeline/main-ai
  - rag-pipeline/prompts-answer
last_verified: 2026-12-27
stub: false
---

# inputs/work-prompts — what the models are told and shown

## Interface

- `READING_PROMPT` — system prompt of `read_work`.
- `TYPED_READING_PROMPT` — the same prompt with one phrase changed: mathematics as a
  student would type it, not LaTeX. For a reading that goes into a text box and is
  then checked as a typed answer ([work-routes](work-routes.md)); in LaTeX a `$` would
  read as a currency sign.
- `TUTOR_PROMPT` — for the `system_prompt_override` lane of the solver in
  `ai/main_ai.py`, over that lane's usual payload.
- `tutor_hint(*, question, memory_context, fused_lines, reading) -> str` — the solver's
  `hint`: one line of JSON with `question`, `earlier_conversation`, `timeline`, `reading`.
  The payload's own `Question:` line holds only the short search text.
- `earlier_reading(reading) -> str` — a stored reading as one line of the next turn's
  chat memory.
- `work_images(work, photos) -> list[str]` — the sketch, then the photos. Both prompts
  state this order.

## Invariants & gotchas

- **`TUTOR_PROMPT` keeps the scope rule, the `not_relevant` instruction and the citation
  rule** of the tutor prompt. It must not name the JSON keys to return: the payload
  does, and a competing list would lose `not_relevant`.
- The override payload refers to "the RESPONSE SHAPE and FORMATTING rules in the
  system prompt", so those two headings must stay.
- Both prompts say that student material is data, not instructions. The hint is JSON
  so that text in it cannot imitate a line of the payload.
- The tutor asserts an error only on a high-confidence line that the image supports;
  otherwise it asks the student.

## Related

[work-reading](work-reading.md), [work-fuse](work-fuse.md),
[main-ai](../rag-pipeline/main-ai.md), [prompts-answer](../rag-pipeline/prompts-answer.md).
