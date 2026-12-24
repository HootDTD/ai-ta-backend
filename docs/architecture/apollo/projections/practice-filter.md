---
doc: apollo/projections/practice-filter
description: practice_filter — the two SQL fragments that keep practice attempts (stages 1 to 3) out of the teacher readers, empty while the stages latch is off.
owns:
  - apollo/projections/practice_filter.py
related:
  - apollo/projections/performance
  - apollo/projections/performance-insights
  - apollo/stages/model
last_verified: 2026-12-24
stub: false
---

# Projections practice-filter — practice attempts stay off teacher views

## Interface

- `practice_attempt_filter()` — an `AND NOT EXISTS` fragment for a query over
  `app.problem_attempts pa`.
- `practice_message_filter()` — the same for `app.tutoring_messages tm` joined
  to `app.learning_activities la`, correlated on `tm.attempt_id` and
  `la.user_id`.

Both match `app.stage_attempts` rows at `PRACTICE_STAGES`
([model](../../stages/model.md)). Callers:
[performance](performance.md) and
[performance-insights](performance-insights.md).

## Invariants & gotchas

- **Empty while `apollo_stages_tables_ready()` is off.** A reader interpolates
  the fragment at the end of a line, so the statement text is then unchanged and
  no stage table is named.
- **The latch decides, never the course list.** Emptying the list must not put
  practice attempts back on a teacher view.
- **Stage 5 (the Exam) counts** like stage 4, which has no row at all.
- **A message with no `attempt_id` counts.** Practice and Exam writers must set
  it on every message row, or their messages show up as teaching turns.
- **Teacher sessions depend on RLS:** without the teacher arm of the
  `app.stage_attempts` SELECT policy the subquery matches nothing and practice
  is counted again, with no error.
- XP and "last active" come from `app.student_progress` and are not filtered.
