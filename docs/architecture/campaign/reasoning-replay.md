---
doc: campaign/reasoning-replay
description: Live, paid replay of the at-Done grader with the grade-on-reasoning rule off and on.
owns:
  - campaign/reasoning_replay.py
related:
  - apollo/overseer/transcript-coverage
  - apollo/conversation/handlers/done
  - campaign/transcript-replay
  - campaign/turn-replay
last_verified: 2026-12-23
stub: false
---

# campaign/reasoning-replay — the rule, off against on

Measures what `reasoning_rule` changes. The real adjudicator runs on its own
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
```

Exit 0 complete, 3 budget stop, 2 refused. The last line is the total spent.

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
