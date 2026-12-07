---
doc: apollo/conversation/questioning/skeleton-writer
description: Flag-gated content-blind question writer; optionally makes the Jev node judge the only per-turn grader.
owns:
  - apollo/smart_questions/skeleton_writer.py
related:
  - apollo/conversation/questioning/unified
  - apollo/conversation/questioning/controller
  - apollo/overseer/jev-node-judge
  - apollo/schemas/problem
last_verified: 2026-12-06
stub: false
---

## Interface

- `enabled()` / `judge_name()` read the two flags below.
- `gpt_grades(graph, tally, updates)` and async `jev_grades(graph, transcript)` both
  return `{node_id: {"grade": covered|partial|incorrect|not_covered, ...}}` for
  graded nodes. Jev rows also carry `confidence` and, when touched,
  `student_message_number` (1-based student turn that earned the grade).
- `choose_candidates(grades, asked, allowed)` returns `(mode, node_ids)`.
- `build_view(...)` builds the skeleton; `assert_private_absent()` raises
  `ValueError` on any private reference string.
- async `write(...)` (GPT-tally path) returns `(private target id, question)`.
- async `judge_and_ask(...)` (Jev path) returns a `UnifiedQuestionResult`.

## Data flow

Two paths, chosen by `APOLLO_SKELETON_WRITER_JUDGE`:

- **`gpt` (default).** `unified.evaluate_and_ask` grades as before and calls
  `write()` in place of its own question text. Grades are the tally statuses
  mapped understood/tentative/conflicting/missing to
  covered/partial/incorrect/not_covered; candidates are limited to the judge's
  askable set.
- **`jev`.** `controller.plan_next_question` calls `judge_and_ask()` INSTEAD of
  the unified call. `jev_node_judge.judge_transcript` grades every student turn
  against every graded node; the best label per node wins. Those grades become
  the tally updates (evidence = the winning student message verbatim), decide
  `done` (budget spent, or no candidate left) and pick the candidates. No GPT
  grading call is made. If Jev raises, the controller logs
  `apollo_skeleton_writer jev_failed` and runs the unified call for that turn.

Target order is fixed in code: `discover` first (every not-covered node still
under `MAX_ASKS_PER_NODE`), otherwise `probe` the weakest touched nodes
(`incorrect` before `partial`). The writer model picks one node from that list.

The skeleton holds, per node: opaque id (`n1..nk`, shuffled with the attempt id as
seed), category, grade fields, `times_asked` and degree counts; edges are opaque
endpoints plus type. Category comes from `payload_extra.skeleton.categories`
(or the schema's `skeleton` field), else the entry type. The public problem text,
the mode and the served conversation are added AFTER the skeleton-only privacy
check. Student quotes are not sent in the skeleton; the conversation carries them.

## Invariants & gotchas

- No private id, label, content string or misconception text may occur in the
  serialized skeleton. The guard is literal and fail-closed: a category that
  contains a node id as a substring raises.
- A draft passes only if its target is a candidate and it holds exactly one
  question mark, at the end. One regeneration; then the fixed neutral question
  against the first candidate (Jev path) or the judge's target (GPT path). On the
  Jev path that fallback is reported as `fallback_served`, so a node's first
  neutral probe is not charged.
- The prompt forbids subject knowledge beyond the problem text and the student's
  words, and forbids attributing problem-statement text to the student. These
  are prompt rules, not code checks.
- The leak belt runs (telemetry only) on the GPT path; it is not run on the Jev
  path.
- One log line per writer turn: target, regeneration, fallback, latency, judge,
  judge latency, mode, candidates and grades. The Jev path logs `action=done`
  when it stops.

## Env flags

- `APOLLO_SKELETON_WRITER_ENABLED`: default OFF; 1/true/yes/on.
- `APOLLO_SKELETON_WRITER_JUDGE`: `gpt` (default) or `jev`. `jev` needs
  `JEV_API_KEY`.
- `APOLLO_SKELETON_WRITER_MODEL`: writer model; falls back to
  `APOLLO_UNIFIED_QUESTION_MODEL`, then the unified default. Reasoning effort is
  sent only to models the unified call treats as reasoning models.

## Related

`questioning/unified` owns the GPT judge and leak telemetry; `questioning/controller`
owns persistence and the Jev branch; `overseer/jev-node-judge` owns the judge;
`schemas/problem` keeps category metadata out of serialized API payloads.
