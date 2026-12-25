---
doc: apollo/stages/practice/sources-and-leaks
description: The checks that stop Hoot's text giving away an open step's value, formula or the next step (code, and one small model check), a step's course sources with their filters and citation chips, and the formula-name match.
owns:
  - apollo/stages/practice/leak_checks.py
  - apollo/stages/practice/citations.py
  - apollo/stages/practice/formula_names.py
  - apollo/stages/practice/draft_check.py
related:
  - apollo/stages/practice/_index
  - apollo/stages/practice/engine
  - apollo/stages/rounding
  - apollo/stages/structured-llm
  - apollo/conversation/hoot-bridge-reference-answer
  - rag-pipeline/_index
last_verified: 2026-12-25
stub: false
---

# apollo/stages/practice/sources-and-leaks

The one model call is `draft_check`; everything else here is code.

## Interface

### Formula names (`formula_names.py`)

- `formula_names(step)`: the formula name and its non-blank aliases.
- `mentions(text, phrase)`: whole words, any case, any spacing, straight and
  curly apostrophes alike.
- `safe_step_names(script)`: the step names, with `Step N` for one that mentions
  another step's formula. The authoring check holds a name only to its own.

### Leak checks (`leak_checks.py`)

- `leak_context(script, state, *, stage, problem, student_text="",
  writer_text="", withhold_answer=False, hinted_step=None, shown_steps=()) ->
  LeakContext`, from
  the state **after** the turn's transition. Walkthrough also reveals the current
  step's inputs.
- `check_draft(reply, citations, context, stage, offered_ids)`
  returns codes: `number` (reply or a chip excerpt), `symbolic`, `token_run`
  (8 tokens of a withheld worked line or idea text), `citation` (an `[Sn]` not
  offered), `formula` (a withheld name in the reply or a chip's excerpt, label,
  file or section), `placement` (Guided, below).
- `scrub_script_text(text, context)`: the text, or `None` when it states an open
  number. For the judge, which must read formula names and idea text.
- `scrub_for_student(text, context)`: also `None` when it names a withheld
  formula. For script text that goes to the writer or the student. The authoring
  check holds a step's texts only to its own formula, so another's can appear.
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

### Placing givens (Guided only)

Before a hint on the step in play (and unless it owes only a reason),
`LeakContext.unplaced` holds its given, constant and material inputs.
`places_a_given` flags "v1 = 2", "v1 is 2", "2 m/s for v1", a math span with a
given and an `=`, or with two givens. Free: an earlier step's result, a value the
student typed, one the problem statement places itself, and the inputs of
`shown_steps` (closed this turn, their worked lines quotable). Placing in words
("the upstream speed") is left to the prompt.

### Formulas and the next step (Guided and Coached only)

- Withheld names: every name and alias of a step still to do whose
  `formula_revealed` is false. Exempt: a name shared with a revealed step still
  to do, and a name in the problem text or `student_text`. Closing a step does
  not free its name for a later one.
- `student_text` is the caller's choice: in Guided the student's messages of the
  current step, in Coached every message of the attempt, so there a name written
  anywhere in the attempt is exempt.
- The name match is whole words only. No word lists or alias patches.
- `draft_check.check_withheld(reply, context, *, ask) -> (violations, usage)`:
  one structured call (`ask(purpose, system, payload, schema)`) returning
  `gives_formula` and `gives_next_step`, for what words the name match cannot
  see. Purpose `leak_judge`, given up after `TIMEOUT_S` (6 s). It is not called
  when no formula is withheld and no step is unearned (Walkthrough always).
  Steps are unearned in Coached on a turn without a hint. Violations are
  `formula` and `next_step`; a failed or slow call lets the draft through and
  logs one line without text.

### Sources (`citations.py`)

- `find_step_sources(db, *, context, script, step_index, state) -> StepSources`:
  one lookup (`top_k=4`, 1200 tokens, 6 s). Any failure gives no sources and one
  log line (class, kind and frames), and leaves `db`'s transaction alone.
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
(`database/session.read_only_session`). That session bypasses row security, so the attempt's
`course_id` on every query is the only wall between courses. `db` only reads the
problem row.

Survivors (both entry points): not a solution document, solution-kind snippet or
the problem's own source document; no value or expression of an open step or of
the final answer; rapidfuzz partial ratio with the problem text at most
`PROBLEM_OVERLAP_THRESHOLD`. Logs carry counts, never snippet text.

At stages 2 and 3 `reload_step_sources` also drops a snippet whose title,
section or text holds a withheld name. Lookup does not, so the chunk id is kept
and the source returns once the formula is revealed.

## Env flags

None.
