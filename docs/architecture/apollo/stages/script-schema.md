---
doc: apollo/stages/script_schema
description: The step script's draft and stored pydantic models, the strict JSON schema sent to the model, and the one definition of a derived value.
owns:
  - apollo/stages/script_schema.py
related:
  - apollo/stages/_index
  - apollo/stages/safe_expr
  - apollo/stages/structured-llm
  - apollo/stages/scripts
last_verified: 2026-12-24
stub: false
---

# apollo/stages/script_schema

## Interface

- `ScriptDraft`: what the writer model returns. `route`, `constants`,
  `answer {symbol, unit}`, `steps` of `ScriptStep`; `checks` is a union on
  `type`: `NumericCheck`, `SymbolicCheck`, `IdeaCheck`.
- `StoredScript`, `StoredStep`, `StoredInput`, `StoredNumericCheck`,
  `StoredSymbolicCheck`, `StoredIdeaCheck`: the draft plus code-filled fields
  (`kind`, `version`, `carry_sig_figs`, `checks_summary`, `formula.display`,
  input `value`/`verified`, expected values, tolerance, worked lines,
  diagnostics, leak check, samples). Code-filled numbers are decimal strings.
- `derived_names(step, check_index)`: step-sourced inputs plus earlier results
  of the same step. Tolerance, diagnostics and the carried-slip rule use it.
- `evaluation_inputs(stored_step, check_index) -> dict[str, Decimal]`: stored
  input values plus earlier numeric results of the step.
- `ProblemFacts`: `problem_text`, `given_values`, `target_unknown`, `steps`;
  `from_row(Problem)` or `from_payload(dict)`.
- `strict_json_schema(model)`, `SCRIPT_DRAFT_SCHEMA`, `script_sha(stored)`,
  `document_sha(column_value)`.

## Invariants & gotchas

- The draft has no field for an expected value, tolerance, kind, version or
  `carry_sig_figs`; `extra="forbid"` rejects one that is added.
- `input.value` in a draft is honoured only for `material` inputs.
- The strict schema drops length, size and pattern keywords, so the model can
  break them; pydantic enforces them after the call. A live `gpt-6.2-sol`
  probe accepted the schema but returned `domain: []` for one symbolic check,
  so a writer prompt has to say `domain` is `[low, high]`.
- Nothing downstream holds an ORM row: a rollback expires it. `ProblemFacts`
  deep-copies the reference steps.
- `tests/fixtures/scripts/` holds hand-written drafts for five packaged
  problems, each as `{problem_file, draft}`.

## Related

`apollo/stages/_index`, `apollo/stages/safe_expr`, `apollo/stages/structured-llm`.
