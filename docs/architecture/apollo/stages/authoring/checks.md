---
doc: apollo/stages/authoring/checks
description: The five checks a model-written problem passes before it is stored, what each failure means and which one may be repaired.
owns:
  - apollo/stages/authoring/checks.py
related:
  - apollo/stages/authoring/_index
  - apollo/stages/authoring/writer
  - apollo/stages/script_eval
  - apollo/stages/rounding
  - apollo/provisioning/promotion-lint
  - apollo/provisioning/problem-leak-guard
  - apollo/stages/structured-llm
last_verified: 2026-12-24
stub: false
---

# apollo/stages/authoring — checks

## Interface

Run in this order, free before paid. All are synchronous, with no database. A
`CheckFailure(check, reason, repairable)` has `check` one of `format`,
`numbers`, `near_copy`, `cold_solve`, `leak`. The last three return it or `None`.

- `check_format(data, brief, *, code, difficulty)` returns
  `FormattedProblem(draft, payload, facts)`; `payload` is annotated (entity
  keys, declared paths).
- `check_numbers(draft, facts)` returns the `StoredScript`.
- `check_near_copy(problem_text, brief)`.
- `check_cold_solve(facts, stored, *, charges, client=None)`.
- `check_leak(payload, stored, *, charges, client=None)`.

## Invariants & gotchas

- **Format.** `ProblemDraft`, then `run_promotion_lint` with the content gates
  minus gate 9 (it refutes right answers; the residual check replaces it). Every
  failure is repairable except gate 8, a duplicate, which is `near_copy`.
- **Numbers.** `evaluate_script` with no material documents. Format failures
  only are `format` and repairable; any correctness failure is `numbers` and not
  (a repair would fit the number to the check). A numeric script, or a
  conceptual one with a numeric check, also needs one reference equation the
  residual check verified. A symbolic script may have none.
- **Near-copy.** Lower-case, superscript digits written as `^n`, spaces collapsed
  and removed around operators, numbers replaced by `#`:
  similarity 85 or more AND the same multiset of formula tokens, against every
  existing text. Similarity alone is useless: different calculus problems score
  up to 99. A test holds the one packaged pair the rule flags.
- **Cold solve.** The solver is sent `{problem_text}` only. Numeric: the number
  must be accepted by `judge_numeric`; symbolic: `judge_symbolic` must say
  `correct` (unreadable fails); conceptual: one `idea_compare` call, sent the
  text, the reference steps and the blind solution, must answer yes to both
  "same conclusion" and "valid reasoning". A different valid method passes: the
  earlier rule (every reference idea present) threw good proofs away.
- **A number asked for in words** (a prose target makes the script conceptual):
  a number from the blind solve must be accepted by `judge_numeric` against one
  of the script's numeric checks, and `idea_compare` is also sent those values
  as `computed`.
- Outage kinds (`timeout`,
  `transport`, `rate_limited`, `bad_request`) raise; an unusable reply fails.
- **Leak.** A script first fails when its final value (with no answer symbol, the
  last numeric check's) rounded or not, is in the text and is not a given. Then `check_problem_leak`, which calls a
  failed judge "not leaked": `LeakJudgeAdapter` routes it through `paid_call`,
  drops `temperature` and the number bounds, and records `failed`. A failed
  judge or a judge verdict with confidence 0.0 discards, outages included.
- Only a numeric script may be cleared without the judge. For the others the
  guard extracts junk answers from any `=` in the last step, so a clean
  deterministic verdict is followed by the guard's own judge.
- Every model call is appended to `charges`, failed ones too.
- Logs are `authoring_check check=… result=pass|fail`. Neither they nor a
  `reason` quote the problem text.
