---
doc: apollo/stages/practice/tutor
description: Hoot's two model calls in a practice turn (judge and writer), what each is sent, the draft checks, the regeneration and the code-written fallback.
owns:
  - apollo/stages/practice/tutor.py
  - apollo/stages/practice/tutor_prompt.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/engine
  - apollo/stages/practice/sources-and-leaks
  - apollo/stages/structured-llm
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/tutor

No SymPy and no database. Every call goes through `structured_llm.call_structured`
(purposes `tutor_judge`, `tutor_writer`), looked up on the `tutor` module at call
time so tests and a spend meter can wrap it.

## Interface

- `TurnContext(script, problem, student_message, history, sources)`: `history` is
  `{role: "student"|"hoot", text}` of the step in play only; `sources` is the
  bundle of the step the reply teaches.
- `judge_message(turn, state, stage, readings, *, deadline, student_row) ->
  (JudgeResult, usage)`; the result has been through `engine.verify_quotes`.
- `write_reply(transition, turn, *, deadline, usage, student_row, on_draft) ->
  TutorReply(content, citations, usage, fallback)`; `usage` in is the judge's;
  `on_draft` is called as each draft arrives, before it is checked.
- `build_writer_payload`, `fallback_reply`, `decline_reply`, `usage_totals`.

## Invariants

- The writer is sent only what may be revealed. `expected_value`, `worked_line`
  and `expected_text` appear only for the step this turn closed. A wrong idea is
  sent as `unmet` with no accept id or text; a partly right one carries the text
  of the one accept part that is missing (`missing_part`), for the writer to
  draw out and not state. An ask on a numeric check names its unit, and nothing
  the judge wrote is sent. Script text that states an open
  number is left out (`scrub_script_text`).
- The judge is sent the criteria and the saved value and unit of each open
  numeric check of the step in play, never a later step's or a worked line. It
  is told to give a closed form (`sqrt(2)`, `pi/4`) in `number` as written, and
  returns a verdict with each transcription (`same | different | unclear`) and
  `right | partly | wrong` per idea or formula check. A symbolic check is described by its `verify` relation, not its expression.
- Student text appears only in `student_message` and `history`; both prompts
  name those and `sources[*].text` as data.
- Schemas are built per turn and never hold an empty enum: no `cited` without
  sources, no `idea` without an open idea or unreadable symbolic check, no
  `stated` without an open numeric check.
- One `time.monotonic` deadline for the turn. Each blocking call runs in a thread
  under `asyncio.wait_for`; an abandoned thread is still billed and is logged.
- A failed first writer call or judge call is `TutorUnavailableError`. A draft
  that fails `check_draft` (reply and chip excerpts) is written once more if 20 s
  remain; otherwise, or if that fails too, the reply is `fallback_reply`, logged
  as `tutor_leak_check_failed` with the 0-based step and the checks.
- A `decline` transition makes no writer call.
- `usage` sums the calls that returned usage; `cost_usd` is a string.
- Prompt shas are pinned in `test_tutor_prompt.py`.

## Plug points for Guided and Coached

`_PAYLOADS` (writer payload per stage), `_JUDGE_FIELDS` (judge schema fields per
stage) and the stage checks in `leak_checks`. `_judge_payload` and
`fallback_reply` were written for Walkthrough and need the same review.

## Env flags

None.
