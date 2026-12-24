---
doc: apollo/stages/recommendation
description: Plain rules that pick the preselected stage from the latest finished attempt on a concept.
owns:
  - apollo/stages/recommendation.py
related:
  - apollo/stages/_index
  - apollo/stages/history
  - apollo/stages/model
last_verified: 2026-12-24
stub: false
---

# apollo/stages/recommendation

## Interface

- `FinishedAttempt(attempt_id, stage, band, summary)`: `band` is the served
  grade word (stages 4 and 5), `summary` is `practice_state.summary`
  (`steps_total`, `shown`, `hinted_or_retried`; stages 1 to 3).
- `recommend(latest, available)` → `Recommendation(stage, reason_code, reason,
  harder)`.

## Data flow

Pure. Called by [picker](picker.md).

## Invariants & gotchas

| Latest finished attempt | Stage | `reason_code` |
|---|---|---|
| none | 1 | `new_concept` |
| practice, nothing shown, at most one step hinted or retried | one up | `clean_run` |
| practice, half or more shown | one down, floor 1 | `needed_help` |
| practice otherwise, or a missing or malformed summary | same | `same_again` |
| stage 4: advanced / intermediate / beginner | 5 / 4 / 3 | `apollo_*` |
| stage 5: advanced / intermediate / beginner | 5 / 5 / 4 | `exam_*` |
| stage 4 or 5, no known grade word | same | `same_again` |

- A stage not in `available` falls to the nearest one below, else above.
  `available` must hold 4. The recommendation never removes a stage.
- `reason` never names the recommended stage, only the practice stage the
  student just finished cleanly. The `clean_run` sentence covers no help and
  one hint or retry alike.
- `harder` is set for `exam_advanced` only; it is a display flag.

## Env flags

None.
