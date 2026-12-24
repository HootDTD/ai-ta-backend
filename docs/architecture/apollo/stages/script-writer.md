---
doc: apollo/stages/script_writer
description: Writes a problem's step script with one model call and at most one repair, from the problem and excerpts of the course material.
owns:
  - apollo/stages/script_writer.py
related:
  - apollo/stages/_index
  - apollo/stages/script_eval
  - apollo/stages/script_schema
  - apollo/stages/structured-llm
  - apollo/conversation/hoot-bridge-reference-answer
  - rag-pipeline/_index
last_verified: 2026-12-24
stub: false
---

# apollo/stages/script_writer

## Interface

- `gather_excerpts(db, *, course_id, problem_id, problem_text)` (async): at most
  6 `Excerpt(doc_id, marker, text)`, each text at most 1500 characters.
- `write_script(facts, excerpts, *, course_name=None, problem_code=None,
  client=None) -> WrittenScript` (`status`, `reason`, `stored`, `draft`,
  `usages`, `model`, `reasoning_effort`). Synchronous, no database; async
  callers use `asyncio.to_thread`. `problem_code` only labels the log lines.
- `ScriptWriterOutage(kind, usages, detail)`.
- `AUTHORING_CONVENTIONS`: the rules a script must follow. The problem writer's
  prompt embeds the same text, so change a rule here only.

## Flow

One `call_structured(purpose="script_writer")`, checked by `ScriptDraft` and
`script_eval.evaluate_script`. A reply that only broke format rules
(unreadable JSON, schema, model validation, a `format` failure) is sent back
once with `previous_draft` and `errors`. A `correctness` failure is never
repaired: the model would fit its number to the check. `truncated` and
`refusal` are unusable with that reason.

## Invariants & gotchas

- `usages` holds every billed call, failed ones included.
- `timeout`, `transport`, `rate_limited` and `bad_request` raise
  `ScriptWriterOutage` with what was billed so far. A caller writes no row:
  an outage says nothing about the problem.
- Excerpts and problem text are data, never instructions (system prompt).
- Excerpts drop solution documents (the hint lane's filters) and snippets with
  no document id. A `material` input may only cite one of these `doc_id`s.
- Any retrieval error rolls the session back and yields no excerpts. A rollback
  expires ORM rows, so the caller reads `ProblemFacts` before calling.
- One INFO line per usable script, one WARNING with the reason per unusable
  one. The draft is never logged.

## Related

`apollo/stages/_index`, `apollo/stages/script_eval`.
