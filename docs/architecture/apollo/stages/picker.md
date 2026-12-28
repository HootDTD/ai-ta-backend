---
doc: apollo/stages/picker
description: The `stages` block of GET /apollo/problems - offered problems, the student's marks and grades, the recommendation and the resumable session.
owns:
  - apollo/stages/picker.py
related:
  - apollo/stages/_index
  - apollo/stages/selection
  - apollo/stages/recommendation
  - apollo/stages/topup
  - apollo/conversation/handlers/browse
last_verified: 2026-12-28
stub: false
---

# apollo/stages/picker

## Interface

- `async build_picker(db, *, user_id, course_id, concept_id, difficulty) -> dict`.
  `handlers/browse` sets it as `stages` for a course with stages on.

| Key | Value |
|---|---|
| `available` | `implemented_stages()` |
| `recommended` | `{stage, reason_code, reason, harder}` |
| `finished` | stages finished on the concept |
| `offered` | stage → problem codes, `available` stages only |
| `done`, `started` | code → stages; codes with none are left out |
| `grades` | `"4"` and `"5"` → code → `{score, letter, band, feedback}` |
| `empty` | stage with nothing offered → `{reason_code, reason, topup_queued, other_difficulties}` |
| `sessions` | code → stage (never `"4"`) → id of the latest finished session ([history](history.md)); codes with none are left out |
| `resume` | `{session_id, stage, problem_id, concept_id, difficulty}`, only when there is one |

## Data flow

`load_stage_pool` (which carries the student's history), `recommend`, and one
`topup_hook.request_topup` per call. No model call and no SymPy.

## Invariants & gotchas

- Stage keys are strings. Problems are named by code.
- `finished` and `recommended` span difficulties, pulled problems included.
  `offered`, `done`, `started`, `grades`, `sessions` and `empty` follow the
  request's difficulty; `done`, `started`, `grades` and `sessions` cover only
  today's pool.
- `resume` is course-wide: any concept. A practice (1 to 3) session whose
  problem has no usable script is left out, since every turn of it is refused.
- A failed top-up request is logged and reads as not queued. Only a queued one
  adds "New ones are being written." to `reason`. In a practice-only course
  stages 4 and 5 read as not queued: what is written there is kept from them.
- Never carries solution, given or target values, provenance or script content.

## Env flags

`APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS`. `handlers/browse` gates on
the latch and the course list.
