---
doc: apollo/stages/_index
description: Router for Apollo stages — the practice stages (1 Walkthrough, 2 Guided, 3 Coached) and the Exam (5) around Teach Apollo (4).
owns: []
related: []
last_verified: 2026-12-28
stub: false
---

# apollo / stages

Stages a student can pick for a problem: 1 Walkthrough, 2 Guided, 3 Coached,
4 Teach Apollo (the existing flow), 5 Exam. All five are served. In place
around them: the step scripts, stage errors and route guards, session start at a
stage, history, selection, the recommendation, the picker block, the stage
snapshot, the top-up with the
[authoring queue](authoring/_index.md) behind it, and the
[practice filter](../projections/practice-filter.md) on the teacher readers.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [model](model.md) | Stage numbers, their groups, CHECK-enum mirrors, `implemented_stages()` | `apollo/stages/__init__.py`, `model.py` |
| [scripts](scripts.md) | Solution fingerprint and the usable-step-script reads | `apollo/stages/scripts.py` |
| [script-schema](script-schema.md) | Step-script draft and stored models, strict JSON schema, derived values | `apollo/stages/script_schema.py` |
| [numparse](numparse.md) | Reading a student's numbers and units | `apollo/stages/numparse.py`, `units.py` |
| [rounding](rounding.md) | Rule 10, the numeric and symbolic verdicts, and the value Hoot shows | `apollo/stages/rounding.py`, `numeric_verdict.py` |
| [exprread](exprread.md) | A student's expression or closed form, never evaluated | `apollo/stages/exprread.py` |
| [safe-expr](safe-expr.md) | Allowlist, evaluator, perturbations and worked lines for model-written expressions | `apollo/stages/safe_expr.py`, `worked_line.py` |
| [sympy-eval](sympy-eval.md) | Authoring-time SymPy: exact values, rounding tolerance, symbolic checks | `apollo/stages/sympy_eval.py` |
| [script-checks](script-checks.md) | The residual check against reference equations and the wrong-answer diagnostics | `apollo/stages/residual.py`, `diagnostics.py` |
| [script-eval](script-eval.md) | From a draft to a stored script or the reasons it is not usable | `apollo/stages/script_eval.py` |
| [script-writer](script-writer.md) | Excerpts, the writing prompt, one call and at most one repair; storing and the course run | `apollo/stages/script_writer.py`, `script_store.py` |
| [number-note](number-note.md) | The wrong-number note of a graded report | `apollo/stages/number_reader.py`, `number_note.py` |
| [structured-llm](structured-llm.md) | The one pinned, schema-checked chat model call | `apollo/agent/structured_llm.py` |
| [errors](errors.md) | Every stage refusal, one class per wire code | `apollo/stages/errors.py` |
| [guards](guards.md) | Route guards, `StageContext`, stored-grade replay | `apollo/stages/guards.py`, `replay.py` |
| [history](history.md) | What a student has done, stage by stage, and what is resumable | `apollo/stages/history.py` |
| [selection](selection.md) | Which problem a stage may offer and start | `apollo/stages/selection.py` |
| [recommendation](recommendation.md) | Which stage the picker preselects, and why | `apollo/stages/recommendation.py` |
| [picker](picker.md) | The `stages` block of the problem list | `apollo/stages/picker.py` |
| [snapshot](snapshot.md) | Stage keys of GET `/sessions/{id}`, and why a session is closed | `apollo/stages/snapshot.py` |
| [topup](topup.md) | Request for more model-written problems | `apollo/stages/topup_hook.py`, `authoring/topup.py` |
| [practice/_index](practice/_index.md) | sub-router: stages 1 to 3 | `apollo/stages/practice/` |
| [exam/_index](exam/_index.md) | sub-router: stage 5 | `apollo/stages/exam/` |
| [authoring/_index](authoring/_index.md) | sub-router: model-written problems | `apollo/stages/authoring/` |

The ORM for the three stage tables is
[apollo/persistence/stage-models](../persistence/stage-models.md); the DDL is in
`database/supabase-migrations`.

## Cross-cutting invariants

- **New data lives in new tables only.** No existing table or ORM model gains a
  column or relationship.
- **Stage 4 never gets a row.** No `app.stage_attempts` row reads as stage 4.
- **Practised** = a stage row with `stage` in 1, 2, 3 and `opened_at` set.
  Practice refuses, hides and closes nothing: any problem can be started at any
  stage. It only makes the automatic Teach Apollo pick prefer another problem.
- **Protection follows the latch, not the course list**: emptying the list never
  turns a practice or Exam session into a Teach Apollo one.

## Related

`apollo/persistence/_index`, `database/supabase-migrations`.
