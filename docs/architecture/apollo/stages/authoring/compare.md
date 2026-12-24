---
doc: apollo/stages/authoring/compare
description: The model comparison that picks the problem writer — packaged briefs, the guarded runner with its dollar limit, and the report.
owns:
  - apollo/stages/authoring/compare.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/authoring/pipeline
  - platform/config-model-pins
  - platform/ops-seed-scripts
last_verified: 2026-12-24
stub: false
---

# apollo / stages / authoring / compare

**Parent router:** [`_index`](_index.md).

Two candidate writers, the same briefs, the same checks. Run by hand with
`scripts/apollo_stage_problems.py compare`; it makes paid calls.

## Interface

- `COMPARISON_BRIEFS` (ten, in a fixed order) and `SMOKE_BRIEFS` (two, none of
  them in the ten).
- `load_packaged_brief(subject, concept, difficulty)` — a `ConceptBrief` from
  `apollo/subjects` files only: no database, no course excerpts.
- `run_comparison(candidates, briefs, *, max_usd, out, client=None)`.
- `writer_row(candidate)` — swaps the `problem_writer` row of `STAGE_CALLS`
  and restores it. A pair outside `STAGE_CALL_CEILING` is refused before
  anything is sent.
- `render_report(results, *, briefs)`, `answer_of(draft)`.

## Data flow

Brief by brief, every candidate runs `author_problem` once before the next
brief starts. One JSON line per problem is appended to `out`: status, check,
reason, every charge, and the text of the writer's and blind solver's replies.
Nothing is inserted. A rerun with the same file skips `passed` and `discarded`
problems, retries `unfinished` ones and counts all money already in the file.

## Invariants & gotchas

- **The limit is checked per step.** A problem starts, and continues after a
  step, only while the money spent plus the dearest next step (one
  `problem_writer` call at the candidate's row, or `cold_solve` plus
  `idea_compare`) is within `max_usd`. The run stops at the first refusal.
- Only the writer differs between candidates; the checking calls keep their pins.
- One runner at a time: two processes would not see each other's spend, and the
  swapped row is process-wide.
- The report scores only the briefs every candidate finished. Spend per model
  counts every call, unfinished problems included.

## Related

The pins a comparison sets are in [config-model-pins](../../../platform/config-model-pins.md).
