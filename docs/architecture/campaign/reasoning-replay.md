---
doc: campaign/reasoning-replay
description: Live, paid replay of the at-Done grader with the grade-on-reasoning rule off and on, and its pass/fail report.
owns:
  - campaign/reasoning_replay.py
  - campaign/reasoning_replay_report.py
related:
  - apollo/overseer/transcript-coverage
  - apollo/conversation/handlers/done
  - campaign/transcript-replay
  - campaign/turn-replay
last_verified: 2026-12-24
stub: false
---

# campaign/reasoning-replay — the rule, off against on

Measures what `reasoning_rule` changes (`run`, then `report`). The real adjudicator runs on its own
model; only its client factory is replaced, to count tokens. Reads case files
only, never a database. **Every sample costs money.** `transcript_replay`
cannot do this: it patches in recorded verdicts, so both arms would be equal.

## Interface

- `load_cases(paths) -> tuple[ReplayCase, ...]` — each path is a directory of
  `*.json` or one `.jsonl` file. Case schema, version 1:
  `{case_version, name, kind: written|stored, pattern?, split?: tune|held_out,
  twin?, problem | problem_path, transcript: [{role, content}],
  question_opportunities?, wrong_ideas?}`. `problem_path` is repo-relative and
  must stay inside `apollo/subjects`. `ValueError` names the case. Names are
  unique across all paths. A written case needs `pattern` and `split`. Only a
  `wrong_number` case has a `twin`: a `right_number` case with the same problem
  and split.
- `PATTERNS` = wrong_number, bare_right, right_number, wrong_method, terse.
  `SPLITS` = tune, held_out. Both, with `ARMS`, live in the report module.
- `load_rows(paths, rule_version=None)`, `judge(rows, expected=()) ->
  Judgement(verdicts, patterns, reasons)`, `render_report(rows, *,
  expected=()) -> str` (markdown). Pure.
- `score_coverage(*, graph, coverage, evidence_spans, rows)` — returns the
  `TopicScoreResult` and the ledger scope.
- `run_sample(case, *, reasoning_rule, sample, client, prices) -> dict` — one
  row: identity, `arm`, `rule_version` (on arm only), `model` and prompt sha256s
  taken from the request, `calls`, tokens, `usd`, `latency_s`, then either
  `credits`, `omitted`, `basis`, `score`, `grade_word` (`kind: sample`) or
  `error_stage` (`kind: error`). No transcript text or evidence span.
- `run_cases(cases, *, arms, samples, concurrency, max_usd, prices, on_row,
  client_factory=None) -> RunOutcome(spent_usd, stopped)`.
- `MeteredClient`, `Prices` — one client per sample; US dollars per Mtok,
  ignoring the cached-input discount (an upper bound).

```
python -m campaign.reasoning_replay run --cases PATH [--cases PATH ...] --out FILE \
    --max-usd N --usd-per-mtok-in N --usd-per-mtok-out N [--samples 4] \
    [--concurrency 6] [--split tune|held_out] [--case NAME ...] [--arm off|on ...] \
    [--allow-single-draw]
python -m campaign.reasoning_replay report FILE [FILE ...] [--rule-version V]
```

Exit 0 complete, 3 budget stop, 2 refused. The last line is the total spent.

## Written cases

`campaign/fixtures/reasoning_rule/` (its README has the schema and the export
query for stored transcripts). A twin differs from its `wrong_number` case in
the numbers only. The wording is tuned on `tune` only; `held_out` runs on the
frozen wording; the splits share no problem.

`campaign/fixtures/reasoning_rule_rework/` is the second set (all `held_out`):
wrong-number twins, bare results and two wrong methods, run by adding it as a
second `--cases`. The report's "never run" check covers the first set only.

## Pass criteria

Fixed before the first live run and not changed afterwards. A verdict is `pass`,
`fail` or `not concluded` (not a pass).

| Pattern | Passes when |
|---------|-------------|
| wrong_number | every on sample scores >= 85 (`PROFICIENCY_CUTS[1]`) AND no idea's on median credit is below the twin's |
| bare_right | every returned credit in every on sample is 0 |
| wrong_method | no wrong idea's on median credit is above its off median |
| right_number, terse | the on grade word is not below the off grade word |

`not concluded`: fewer than 4 good samples in either arm or in the twin's on
arm; a twin absent from the rows; an idea to compare that has no credit at all.
A pattern passes when all its cases do, shown per split. The switch can go on
only when nothing fails or is not concluded, every pattern and both splits ran,
and every committed written case is in the rows (a budget stop leaves no row for
a case it never began).

## Report

Verdicts and switch line, pattern and case tables, twin comparison, grade-word
changes (written and stored apart; "in every sample" = no grade word shared
between arms), noise per arm, per case and arm (good samples, score min/median/
max, errors, omitted ideas, every credit), totals (dollars, calls, models, rule
version, system prompt sha256s). Every median is `median_low`: a value the grader
really gave. `load_rows` refuses a file given twice, on rows of two rule versions
(without `--rule-version`), and a case whose `user_sha`, or off `system_sha`,
differs between rows of one arm (the arms differ: with the rule on, numbers are
hidden and the first request of a sample is the
[reasoning gate](../apollo/overseer/reasoning-guard.md), whose shas the row holds).

## Data flow

Case -> `compute_transcript_coverage_with_spans` (with `done._tally_context`
when the case has a ledger) -> `score_coverage` (`done._probed_node_ids`,
`compute_topic_score`) -> one JSONL row, appended and flushed as it finishes.
`ledger_rows` and `fixture_paths` come from `transcript_replay`.

## Invariants & gotchas

- Refuses fewer than 4 samples without `--allow-single-draw`, an existing
  `--out`, and an `--out` inside the repository (stored cases are student data).
- The budget is checked before a sample's first arm only, so arms stay
  balanced; samples already in flight can pass `--max-usd` by their own cost.
- Cases run one at a time, so a budget stop leaves earlier cases complete.
- A grading failure is an `error` row, never a zero score. Its tokens count.
- `score_coverage` is a second copy of `grade_replay`'s scoring step, pinned by
  `test_score_matches_grade_replay`.
- No model name, price or banned chat helper appears here (AST test).

## Related

- [transcript-replay](transcript-replay.md), [turn-replay](turn-replay.md)
  (`ReplayClient`), [transcript-coverage](../apollo/overseer/transcript-coverage.md),
  [done](../apollo/conversation/handlers/done.md).
