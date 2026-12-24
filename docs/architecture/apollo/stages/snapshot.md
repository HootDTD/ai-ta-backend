---
doc: apollo/stages/snapshot
description: What the stages add to GET /apollo/sessions/{id} - the stage, the public tutor message fields, a pulled problem and why a session is closed.
owns:
  - apollo/stages/snapshot.py
related:
  - apollo/stages/_index
  - apollo/conversation/handlers/lifecycle
  - apollo/stages/practice/routes
  - apollo/stages/exam/routes
last_verified: 2026-12-24
stub: false
---

# apollo/stages/snapshot

## Interface

- `async build_stage_snapshot(db, *, session, attempt_id, messages) -> dict` —
  keys that `handlers/lifecycle.handle_get_session` lays over its own payload
  while the latch is on. `{}` for a session with no stage row in a course that
  is not on.

| Key | When | Value |
|---|---|---|
| `stage` | always | the stage row's, else 4 |
| `closed` | session not `active` | `{reason_code, reason}` |
| `ask_hoot_available` | stage row | `false` |
| `messages` | stage row | `{id, role, content, turn_index}`; `hoot_tutor` rows add `intent` and, when well formed, `citations`, `step`, `action` |
| `problem` | stage row, problem pulled | the six public keys, never the solution |
| practice or Exam keys | stage row | from `practice.snapshot.build` (1 to 3) or `exam.snapshot.build` (5) |

`reason_code`, first match: `problem_withdrawn` (current problem quarantined),
`replaced` (a later tutoring session of the same user and course),
`ended_by_student`. Nothing is stored.

## Invariants & gotchas

- A builder cannot override `stage`, `closed`, `ask_hoot_available`,
  `messages` or a pulled `problem`.
- A stage row decides, not the course list: emptying the list keeps the row's
  keys and `closed`.
- Stored message metadata beyond the three fields (usage, fallback) is never
  sent; a malformed value is dropped.
