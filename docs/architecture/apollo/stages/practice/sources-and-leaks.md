---
doc: apollo/stages/practice/sources-and-leaks
description: The code checks that stop Hoot's text giving away an open step's value, and a step's course sources with their filters and citation chips.
owns:
  - apollo/stages/practice/leak_checks.py
  - apollo/stages/practice/citations.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/engine
  - apollo/stages/rounding
  - apollo/conversation/hoot-bridge-reference-answer
  - rag-pipeline/_index
last_verified: 2026-12-24
stub: false
---

# apollo/stages/practice/sources-and-leaks

No model call.

## Interface

### Leak checks (`leak_checks.py`)

- `leak_context(script, state, *, stage, problem, student_text="",
  writer_text="", withhold_answer=False) -> LeakContext`, from the state **after**
  the turn's transition. Walkthrough also reveals the current step's inputs.
- `check_draft(reply, citations, context, stage, offered_ids, gives_next_step)`
  returns codes: `number` (reply or a chip excerpt), `symbolic`, `token_run`
  (8 tokens of a withheld worked line or idea text), `citation` (an `[Sn]` not
  offered).
- `scrub_script_text(text, context)`: the text, or `None` when it states an open
  number. Use it on every script field before sending it.
- `states_open_value`: number or expression; the source filter.

Numbers are judged one at a time with `rounding.accept` and `is_too_coarse`, with
the written unit converted and with the unit ignored. Not flagged: givens,
constants, revealed inputs, numbers in the problem and in the student's messages,
results of closed steps (also rounded), the page or section of a source marker.
A `strict` check also lets a bare single digit pass after a label word
("good 1", "step 2") or as a list marker. A `weak` check flags a number after the
check's symbol; beside `=`/`≈` or with the step's unit only when the number is
not otherwise visible. Text over `MAX_TEXT_CHARS` counts as a leak.

Not seen: spelled-out numbers, digits given one by one, unevaluated arithmetic,
values derived from the student's own, too-coarse roundings, an expression
outside a math span or an `=` clause.

### Sources (`citations.py`)

- `find_step_sources(db, *, context, script, step_index, state) -> StepSources`:
  one lookup (`top_k=4`, 1200 tokens, 6 s). Any failure gives no sources and one
  log line, and leaves `db`'s transaction alone.
- `reload_step_sources(...) -> SourceBundle`: re-reads the stored chunk ids
  through `active_document_conditions`, so week gating applies on every turn.
- `render_sources(reply, cited, bundle) -> (content, chips)`: `[S1]` becomes the
  marker, unknown ids and unoffered page, section or week markers are removed,
  chips are the cited survivors. `format_answer` is never used.
- `source_note(input, survivors)`: the script's note for given, constant and step
  inputs or a surviving document, else `WITHHELD_NOTE`.

A turn runs as `app_runtime` with the student's claims, which cannot read
`app.provisioning_runs` or `app.uploads` (both teacher-only): the solution
exclusion would be empty and no weekly notes or slides visible. The exclusion,
the lookup and the reload therefore run on a read-only owner session
(`_lookup_session`). That session bypasses row security, so the attempt's
`course_id` on every query is the only wall between courses. `db` only reads the
problem row.

Survivors (both entry points): not a solution document, solution-kind snippet or
the problem's own source document; no value or expression of an open step or of
the final answer; rapidfuzz partial ratio with the problem text at most
`PROBLEM_OVERLAP_THRESHOLD`. Logs carry counts, never snippet text.

## Plug points for Guided and Coached

`_formula_violations` (check 2) and `_next_step_violations` (check 3) return
nothing at stage 1 and raise `NotImplementedError` at stages 2 and 3. Theirs too:
dropping snippets that name a withheld formula in `_survivors`.

## Env flags

None.
