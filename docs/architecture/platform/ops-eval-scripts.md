---
doc: platform/ops-eval-scripts
description: The manual eval/smoke/spike scripts (live-LLM, cost money, never on the CI path) — DAG-4 granularity, iterative-scan recall, pgvector smoke, wave-1 live smoke, the input-model check, and the RQ3 edge-extraction spike
owns:
  - scripts/check_input_models.py
  - scripts/dag4_granularity_eval.py
  - scripts/eval_iterative_scan_recall.py
  - scripts/test_search.py
  - scripts/wave1_live_smoke.py
  - scripts/spikes/rq3_edge_extraction.py
  - scripts/spikes/rq3_results.json
related:
  - rag-pipeline/hybrid-search
  - apollo/provisioning/authored-sets/graph-derivation
  - inputs/work-reading
  - inputs/speech
  - inputs/live-observe
last_verified: 2026-12-26
stub: false
---

# platform/ops-eval-scripts — manual eval / smoke / spikes

Grouped one-shots (R3): non-pytest, live-LLM diagnostics that hit the network and
cost money — **never on the CI path**. Each reads `OPENAI_API_KEY` from the
checkout `.env` and never modifies it.

## Interface

- **`check_input_models.py`** — one small call for each way the whiteboard and speech
  inputs use a model: with an image, the real `read_work`, the real `observe`, and
  the solver model through the Responses API; and the real `mint_transcription_secret`
  (no audio is sent). Prints `ok` or `FAILED` per call and exits
  1 on any failure. Its logic is tested in `tests/inputs/test_check_input_models.py`.
- **`dag4_granularity_eval.py`** — compares legacy vs KC-grained
  `derive_reference_graph` with `APOLLO_KC_GRANULARITY` off/on over six inline
  fixtures (three calculus, three qualitative management); reports node
  counts + defect/retry behavior.
- **`eval_iterative_scan_recall.py`** — retrieval-tuning gate comparing a TRUE
  brute-force scan (planner forced off HNSW) vs the relaxed HNSW iterative-scan
  top-k of `hybrid_search`, over ≥3 query types.
- **`test_search.py`** — a quick pgvector hybrid-search smoke against the Gen-3
  schema (`Course`/`Document`/`DocumentChunk`); loads `.env`.
- **`wave1_live_smoke.py`** — four live DAG-3 prompt scenarios end-to-end through
  the defect-retry harness + gate-9 lint.
- **`spikes/rq3_edge_extraction.py`** — the RQ3 spike measuring GPT-4o typed-KG-
  edge validity by replaying teaching transcripts; `spikes/rq3_results.json` is
  its captured output.

## Invariants & gotchas

- **`scripts/test_search.py` is a live harness, NOT a pytest test** — it is
  OWNED here and must not be caught by a `test_*`/test-dir exclusion glob (§6.2).
- These are diagnostics, not shipped code — `.coveragerc` omits the live-LLM
  smokes (`wave1_live_smoke.py`, `dag4_granularity_eval.py`) so they can't starve
  the patch-coverage gate.
- `dag4`/`wave1`/`rq3` carry hardcoded local `.env` paths from their author's
  machine — adjust before running elsewhere.

## Env flags

`OPENAI_API_KEY`, `SUPABASE_DB_URL`, `APOLLO_KC_GRANULARITY`,
`HNSW_ITERATIVE_SCAN`/`HNSW_EF_SEARCH` (read via the systems under test).

## Related

`rag-pipeline/hybrid-search` (the retrieval system the recall/smoke evals probe),
`apollo/provisioning/authored-sets/graph-derivation` (the KG derivation
`dag4`/`wave1` exercise).
