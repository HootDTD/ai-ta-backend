---
doc: apollo/stages/errors
description: Every refusal the stages answer with, one exception class per wire error code, served by one handler.
owns:
  - apollo/stages/errors.py
related:
  - apollo/stages/_index
  - apollo/conversation/routing/router
  - apollo/conversation/routing/errors
last_verified: 2026-12-24
stub: false
---

# apollo/stages/errors

## Interface

- `StageError(ApolloError)` with `error_code`, `status_code` (409), `message`,
  `extras` and an optional keyword-only `message=` override.
- Body: `{error_code, message, **extras}`.

| Code | Status | Extras |
|---|---|---|
| `stages_not_enabled`, `stage_not_available`, `wrong_stage_route` | 409 | |
| `problem_already_practiced`, `problem_withdrawn`, `session_closed` | 409 | |
| `problem_required` | 400 | |
| `step_script_unavailable`, `step_script_changed` | 409 | |
| `practice_turn_in_progress`, `empty_message`, `message_too_long` | 409 | |
| `practice_turn_conflict`, `action_not_allowed`, `turn_limit_reached` | 409 | `practice` |
| `practice_finished` | 409 | `practice`, `recap` |
| `tutor_unavailable` | 503 | `student_message` (null when nothing was saved) |

## Data flow

`apollo.api.stage_error_handler`, registered once for `StageError`, renders every
subclass. The chat stream finds it by the same MRO walk. This package never
imports `apollo.api`.

## Invariants & gotchas

- Messages are what the student reads: plain sentences, no grading vocabulary.
- A new code needs a row in `apollo/stages/tests/test_errors.py`.
