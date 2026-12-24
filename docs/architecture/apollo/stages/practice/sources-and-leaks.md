---
doc: apollo/stages/practice/sources-and-leaks
description: The code checks that stop Hoot's text giving away an open step's value, a step's course sources with their filters and citation chips, and the formula-name match.
owns:
  - apollo/stages/practice/leak_checks.py
  - apollo/stages/practice/citations.py
  - apollo/stages/practice/formula_names.py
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

### Formula names (`formula_names.py`)

- `formula_names(step)`: the formula name and its non-blank aliases.
- `mentions(text, phrase)`: whole words, any case, any spacing, straight and
  curly apostrophes alike.
- `safe_step_names(script)`: the step names, with `Step N` for one that mentions
  another step's formula. The authoring check holds a name only to its own.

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
  one lookup (`top_k=4`, 1200 tokens, 6 s). Any failure rolls `db` back and
  gives no sources, so call it before loading rows to change.
- `reload_step_sources(...) -> SourceBundle`: re-reads the stored chunk ids
  through `active_document_conditions`, so week gating applies on every turn.
- `render_sources(reply, cited, bundle) -> (content, chips)`: `[S1]` becomes the
  marker, unknown ids and unoffered page, section or week markers are removed,
  chips are the cited survivors. `format_answer` is never used.
- `source_note(input, survivors)`: the script's note for given, constant and step
  inputs or a surviving document, else `WITHHELD_NOTE`.

Survivors (both entry points): not a solution document, solution-kind snippet or
the problem's own source document; no value or expression of an open step or of
the final answer; rapidfuzz partial ratio with the problem text at most
`PROBLEM_OVERLAP_THRESHOLD`. Logs carry counts, never snippet text.

**Known limit:** `active_document_conditions` raises
`CardinalityViolation` once a course has a ready weekly upload and a second
document (its current-week subquery is not correlated). Such a turn gets no
sources; see `retrieval/document_visibility.py`.

## Plug points for Guided and Coached

`_formula_violations` (check 2) and `_next_step_violations` (check 3) return
nothing at stage 1 and raise `NotImplementedError` at stages 2 and 3. Theirs too:
dropping snippets that name a withheld formula in `_survivors`.

## Env flags

None.
