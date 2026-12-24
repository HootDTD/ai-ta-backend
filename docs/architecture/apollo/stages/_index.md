---
doc: apollo/stages/_index
description: Router for Apollo stages — the practice stages (1 Walkthrough, 2 Guided, 3 Coached) and the Exam (5) around Teach Apollo (4).
owns: []
related: []
last_verified: 2026-12-24
stub: false
---

# apollo / stages

Stages a student can pick for a problem: 1 Walkthrough, 2 Guided, 3 Coached,
4 Teach Apollo (the existing flow), 5 Exam. So far the stage numbers, the storage
and the step scripts exist; no stage other than 4 is served.

## Leaf docs

| Doc | One-liner | Owns |
|---|---|---|
| [model](model.md) | Stage numbers, their groups, CHECK-enum mirrors, `implemented_stages()` | `apollo/stages/__init__.py`, `model.py`, `practice/__init__.py`, `exam/__init__.py` |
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
| [structured-llm](structured-llm.md) | The one pinned, schema-checked chat model call | `apollo/agent/structured_llm.py` |

The ORM for the three stage tables is
[apollo/persistence/stage-models](../persistence/stage-models.md); the DDL is in
`database/supabase-migrations`.

## Cross-cutting invariants

- **New data lives in new tables only.** No existing table or ORM model gains a
  column or relationship.
- **Stage 4 never gets a row.** No `app.stage_attempts` row reads as stage 4.
- **Practised** = a stage row with `stage` in 1, 2, 3 and `opened_at` set.

## Related

`apollo/persistence/_index`, `database/supabase-migrations`.
