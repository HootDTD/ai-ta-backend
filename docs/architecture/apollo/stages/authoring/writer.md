---
doc: apollo/stages/authoring/writer
description: The problem writer's reply format, the one paid-call record, and the single problem_writer call with what it is told about a concept.
owns:
  - apollo/stages/authoring/problem_draft.py
  - apollo/stages/authoring/paid.py
  - apollo/stages/authoring/writer.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/authoring/queue
  - apollo/stages/script_writer
  - apollo/stages/script_schema
  - apollo/stages/structured-llm
last_verified: 2026-12-24
stub: false
---

# apollo/stages/authoring — writer

## Interface

- `ProblemDraft` (extra keys forbidden, `PROBLEM_DRAFT_SCHEMA` is its strict
  form): `problem_text`, `given_values` as `{symbol, value}` pairs,
  `target_unknown`, `bound_variables`, `reference_solution` (six step types by
  `entry_type`, each `id`, `depends_on`, `content`), `script: ScriptDraft`.
- `to_payload(draft, *, code, concept_slug, difficulty) -> dict`: the public
  problem payload, without the script.
- `paid_call(*, charges, purpose, client=None, **call) -> StructuredResult`:
  `call_structured` that appends one `Charge` (`purpose`, `model`, `tokens_in`,
  `tokens_out`, `cost_usd`, `latency_ms`, `error_kind`), then returns or raises.
- `load_brief(db, *, course_id, concept_id, difficulty) -> ConceptBrief`
  (async, plain data). Raises `ConceptNotFoundError` for a concept that is not
  the course's.
- `write_problem(brief, excerpts, *, difficulty, charges, previous_draft=None,
  errors=(), client=None) -> StructuredResult`: one `problem_writer` call.
  Synchronous; async callers use `asyncio.to_thread`. A non-empty `errors`
  makes it a repair call. It checks nothing beyond the schema.

## Invariants & gotchas

- Code owns step numbers and procedure order (1..N in written order); the model
  has no field for them.
- Strict mode has no free-key maps: givens and a simplification's substitution
  are arrays of pairs, turned into dicts by `to_payload`.
- `bound_variables` stays a top-level payload key: lint gate 7 reads it there.
- Every call is charged. Reported usage is charged as reported, failed replies
  included. `timeout` and `transport` report none but may be billed, so they are
  charged `worst_case_call_usd(purpose)`; `rate_limited` and `bad_request` are 0.
- `existing` holds every tier-2 problem of the concept, pulled ones included.
  `examples` are up to three live ones: not machine-written
  (`provenance.source`) first, then the asked difficulty. A payload that no
  longer validates is skipped with `authoring_example_skipped`.
- The prompt embeds `script_writer.AUTHORING_CONVENTIONS` unchanged; a rule of
  the script or reference format changes there.
- Problem texts, examples and excerpts are data, never instructions.
- Nothing here may import `apollo/provisioning/problem_generation`.
