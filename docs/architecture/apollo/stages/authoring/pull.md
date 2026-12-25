---
doc: apollo/stages/authoring/pull
description: Pulling and restoring model-written problems, retiring a course, and the operator CLI's preflight and listings.
owns:
  - apollo/stages/authoring/pull.py
  - apollo/stages/authoring/preflight.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/authoring/queue
  - apollo/stages/_index
  - platform/ops-seed-scripts
last_verified: 2026-12-25
stub: false
---

# apollo/stages/authoring — pull and preflight

The CLI over both modules is `python -m scripts.apollo_stage_problems`.

## Interface

`pull.py` takes an owner session and leaves the commit to the caller. Each
function returns `Counts(problems, sessions, jobs)`.

- `pull_problem(db, *, course_id, problem_id, reason)`: any problem of the
  course; `None` when it is not the course's.
- `pull_model_written(db, *, course_id, reason)`.
- `restore(db, *, course_id, reason, problem_id=None)`.
- `retire_course(db, *, course_id)`.

`preflight.py` only reads: `run_preflight(db, *, course_id) -> list[Finding]`,
`list_model_written`, `list_documents`, `recent_jobs`, `concept_in_course`.

## Before a course is switched on

Run `documents` and have a person tick every title. It marks the likely answer
keys (title words, or an authored set's `solution` role). An unmarked answer key
uploaded as ordinary material can be quoted to students, and nothing reads file
contents to find one.

## Retiring a course

In this order, or a picker open queues new problems again:

1. take the course off `APOLLO_STAGES_AUTHORING_COURSE_IDS` and restart the web
   process and the worker;
2. run `retire-course`;
3. take the course off `APOLLO_STAGES_COURSE_IDS`.

`retire-course` ends every active session whose current attempt has a stage row,
fails the course's open jobs (`course_retired`), and pulls every model-written
problem with reason `course_retired`. `restore --reason course_retired` brings
the problems back; ended sessions and failed jobs stay as they are.

## Invariants & gotchas

- **Pulling** sets `quarantined_at` and `provenance.pulled = {at, reason}` (a new
  dict, or the change is not saved) and ends the active sessions whose current
  problem was pulled. A problem already quarantined is left as it is.
- **No attempt row and no stage row is written**: finished marks stay, and a
  graded report still replays (`apollo/stages/replay`).
- **Model-written** means `solution_source='generated'` and
  `provenance.writer='apollo_stages'`; the older generator's problems are not.
- **Restore** matches `provenance.pulled.reason` exactly, so a problem pulled
  earlier for another reason stays out, and a quarantine with no `pulled` record
  is never lifted here.
- `retire_course` fails the jobs **before** it pulls: that update waits for a job
  in the middle of inserting, so the pull then sees its problem.
- A pulled practice or Exam session answers 409 `session_closed` (the guard
  tests status first); Teach Apollo routes answer `problem_withdrawn`.
- A teacher cannot delete a concept that has a model-written problem, pulled or
  not.

## Preflight

`fail` (the CLI exits 1): a stage table is missing, the latch is off, the course
is not on the stages list, the daily cap is below the worst case of one job, or no
problem of the course has a usable step script (none at all included: the
Walkthrough would be empty).
`warn`: a concept with no description or fewer than two usable examples; a
concept and difficulty whose teachable problems have no usable step script (run
`apollo_write_step_scripts write` first; a withdrawn one needs `--force`); a
paused job; a job no worker has taken for over an hour, with that age
(`_OVERDUE`; deferred jobs and live leases do not count); a script held back because a course-material value is not confirmed
(`apollo/stages/scripts`). `info`: teachable, scripted and model-written counts per concept and
difficulty; open and deferred jobs; a course not on the authoring list; a pointer
to `documents` for answer keys.
The reasoning-grading list is not reported: only the Done path may read it. The switches are those of the **CLI's own
process**, which may differ from the deployed web and worker processes. With a
stage table missing, the pool and job findings are left out.
