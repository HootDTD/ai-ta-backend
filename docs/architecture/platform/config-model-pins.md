---
doc: platform/config-model-pins
description: config/models.py — the hardcoded model constants; the served solver pin (MAIN_MODEL, MAIN_REASONING_EFFORT) and the call, ceiling and price tables of the Apollo stages and the whiteboard and speech inputs
owns:
  - config/models.py
related:
  - rag-pipeline/main-ai
  - apollo/stages/structured-llm
  - apollo/stages/authoring/compare
  - apollo/stages/number-note
  - inputs/work-reading
last_verified: 2026-12-26
stub: false
---

# platform/config-model-pins — pinned models

The single source of truth for the served solver model, imported at ~15 call
sites, and for the models the Apollo stages and the inputs may call.

## Interface

- `MAIN_MODEL` — the pinned solver model constant.
- `MAIN_REASONING_EFFORT` — the pinned reasoning-effort constant.
- `STAGE_CALLS` — purpose to (model, reasoning effort, completion cap, timeout
  in seconds) for every model call of the Apollo stages, plus `work_reader` and
  `live_observer` for the whiteboard and speech inputs.
  The wrong-number note's `number_reader` row uses the same pair as
  `tutor_judge`.
- `STAGE_CALL_CEILING` — the (model, effort) pairs a stage call may use.
- `STAGE_MODEL_PRICES_USD_PER_MTOK` — model to (input, cached input, output)
  price per million tokens.

## Data flow

Both were Railway env vars read at ~15 call sites with drifting defaults; the
flag reset **hardcodes** them so a model change is now a code change + deploy, by
design. Per-surface overrides still layer on top from the environment
(`APOLLO_MODEL`, `APOLLO_CHEAP_MODEL`, `VISION_ANSWER_MODEL`,
`APOLLO_UNIFIED_QUESTION_MODEL`, `REPORTS_MODEL`).

## Invariants & gotchas

- Do not reintroduce `MAIN_MODEL`/`MAIN_REASONING_EFFORT` as env vars — the
  hardcode is the fix for the pre-reset drift. (Per D15 this doc names the
  constants but not their current values, which are volatile.)
- The authoring rows (`problem_writer`, `cold_solve`, `idea_compare`,
  `leak_judge`) are sized from the writer comparison
  (`apollo/stages/authoring/compare`). A truncated check reply throws the
  problem away, so re-measure before lowering a cap.
- `work_reader` and `live_observer` are not measured yet. A reply over its cap fails the
  call, which for `work_reader` means the turn is not answered. Run
  `scripts/check_input_models.py` after changing either row or `MAIN_MODEL`.
- The stage tables have no env override. Every `STAGE_CALLS` row must be in the
  ceiling and have a price (`apollo/stages/tests/test_model_pins.py`).

## Related

`rag-pipeline/main-ai` is the primary consumer of the served solver model;
`apollo/stages/structured-llm` is the only reader of the stage tables.
