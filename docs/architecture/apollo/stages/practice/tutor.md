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
last_verified: 2026-12-25
stub: false
---

# apollo/stages/practice/tutor

No SymPy and no database. Every call goes through `structured_llm.call_structured`
(purposes `tutor_judge`, `tutor_writer`, and `draft_check`'s `leak_judge`), looked up on the `tutor` module at call
time so tests and a spend meter can wrap it.

## Interface

- `TurnContext(script, problem, student_message, history, sources, attempt_text)`:
  `history` is `{role: "student"|"hoot", text}` of the step in play (at Coached the
  whole attempt may be passed; the last 8 rows are sent); `sources` is the bundle
  of the step the reply teaches; `attempt_text` is every student message of the
  attempt, which Coached needs so a number or formula name typed earlier stays
  usable.
- `judge_message(turn, state, stage, readings, *, deadline, student_row) ->
  (JudgeResult, usage)`; the result has been through `engine.verify_quotes`.
- `write_reply(transition, turn, *, deadline, usage, student_row, on_draft) ->
  TutorReply(content, citations, usage, fallback)`; `usage` in is the judge's;
  `on_draft` is called as each draft arrives, before it is checked.
- `build_writer_payload`, `fallback_reply`, `decline_reply`, `usage_totals`.

## Per stage

`_WRITER_SYSTEMS`, `_JUDGE_SYSTEMS`, `_PAYLOADS`, `_JUDGE_FIELDS` and
`_JUDGE_PAYLOADS` each hold one entry per stage. Judge criteria are cleaned of
open numbers only (`scrub_script_text`), since the judge needs formula names and
idea text; all script text for the writer also loses withheld formula names
(`scrub_for_student`).

- **Walkthrough**: the step's instruction, formula, inputs and `why`; the route on
  `open`. Judge: `kind`, `idea`, `stated`.
- **Guided writer**: the step's name and `why`, `nudge` once nudged,
  `formula_name` once revealed. An open step with an idea check has its `why`
  held back (here and in the code-written reply) until a hint on it is spent or
  it closes, since that text can state the explanation; a numeric-only step's is
  sent from the start. **Placing values** (owner decision, 2026-12-24): the step
  carries `may_place_values` only once a hint is spent on it; without it the
  prompt forbids saying which given goes into which term, script `why` or
  `usual_mistake` text that does so is withheld (the mistake also from the
  code-written fallback), and `check_draft` rejects a
  draft where code can tell (`placement`). Never an instruction, input, display or route
  while the step is open. A step whose result is accepted and that only owes its
  reason carries `owes_reason`; the code-written reply then asks for the why
  (not the relation and inputs), and so does a hint press there, which spends
  nothing. **Guided judge**: Walkthrough's plus `gave_reason`,
  `reason_quote`, `named_formula`, with `why` and the formula among the criteria.
- **Coached writer**: problem, plan verdict and `plan_failing_quote`, done step
  names, this turn's verdicts (no `missing_part`), asks and offer; `wrong_value`
  for wrong work before a plan, which the code-worded fallback and `hint_offer`
  also say (the latter with a request for the plan); a `hint` gives
  the hinted step's name with its nudge or formula name; a step closed this turn
  gives expected values and no worked line. **Coached judge**: every undone step
  with `coached.open_checks`' flat check numbers, the `done_steps` (name and
  instruction), `matched_step`, `verifiable`, `reasons`, and the plan fields until
  the plan is accepted or a step is done. `matched_step` may be a done step (the
  engine makes that a `question`); without it, working one again was reported as a
  route Hoot cannot check. `reasons` stays on undone steps.
- A drop into Walkthrough is rendered as `open` (no step closed) or `feedback`,
  the turns that stage's pinned prompt describes.

## Invariants

- The writer is sent only what may be revealed. `expected_value` appears only for
  a step this turn closed (to six significant figures, `rounding.format_value`),
  as do `worked_line` and `expected_text` (never at Coached). A wrong idea is sent as `unmet` with no accept id or text; a partly
  right one carries the text of the missing accept part (not at Coached), for the
  writer to draw out and not state. An ask about a check names it (a value ask with its unit), and nothing
  the judge wrote is sent.
- The judge is sent the criteria and the saved value and unit of each open
  numeric check (of the step in play; of every undone step at Coached), never a
  worked line. It is told to give a closed form (`sqrt(2)`, `pi/4`) in `number`
  as written, and returns a verdict with each transcription
  (`same | different | unclear`) and `right | partly | wrong` per idea or formula
  check. A symbolic check is described by its `verify` relation, not its
  expression.
- Student text appears only in `student_message`, `history` and
  `plan_failing_quote`; the prompts name those and `sources[*].text` as data.
- Schemas are built per turn and never hold an empty enum: no `cited` without
  sources, no `idea` without an open idea or unreadable symbolic check, no
  `stated` without an open numeric check. Only the Walkthrough writer is asked
  for `gives_next_step`, which nothing reads; at Guided and Coached
  `draft_check` asks a model instead.
- One `time.monotonic` deadline for the turn. Each blocking call runs in a thread
  under `asyncio.wait_for`; an abandoned thread is still billed and is logged.
- A failed first writer call or judge call is `TutorUnavailableError`. A draft
  that fails `check_draft` (reply and chip excerpts), or at Guided and Coached
  `draft_check.check_withheld` (run only once the code checks pass), is written
  once more if 20 s remain; otherwise, or if that fails too, the reply is
  `fallback_reply`, logged as `tutor_leak_check_failed` with the 0-based step
  (`None` at Coached without a hinted or closed step) and the checks.
- Code words these without a writer call (not fallbacks): `decline`, the Coached
  opening, `unverifiable` and `hint_offer`. A `hint_offer` when only reasons are
  owed (the step in play; at Coached, every undone step) says so instead of
  saying there is no further hint.
- The Guided and Coached fallback holds no instruction or input, and a formula
  name only once earned. A Guided step with only idea checks is asked to be
  explained, not computed. A Coached reason ask also says the result is accepted.
- Both fallbacks wrap a shown worked line in `$...$` (it is stored as bare
  LaTeX) unless it already has an unescaped `$`.
- `usage` sums the calls that returned usage; `cost_usd` is a string.
- Prompt shas are pinned in `test_tutor_prompt.py` and
  `test_tutor_prompt_stages.py`.

- The writer's reply is passed through `storable_text` before it is checked,
  stored or streamed, so a NUL or unpaired surrogate cannot fail the turn.

## Env flags

None.
