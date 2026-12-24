---
doc: platform/config-settings
description: config/settings.py — per-request runtime configuration plus backend env-flag getters.
owns:
  - config/settings.py
  - config/__init__.py
related:
  - platform/http-server
  - rag-pipeline/hybrid-search
  - apollo/overseer/wrongness
  - apollo/overseer/jev-node-judge
  - apollo/stages/_index
last_verified: 2026-12-24
stub: false
---

# platform/config-settings — runtime config + env getters

The single authority on these env-flag getters; `retrieval/`, `apollo/`, and
`indexing/` import them broadly and reference this doc rather than re-reading
`os.getenv`. `config/__init__.py` is empty glue.

## Interface

- `RequestConfig` dataclass + `from_env()` + `set_subject()` — the thread-safe
  per-request replacement for module globals; the HTTP server builds one per
  `/ask` so concurrent requests never share subject state.
- Subject-name precedence chain `default < meta < env < cli/server`:
  `set_subject_name` / `get_subject_name` / `get_subject_source` /
  `get_subject_priority` (module-global helpers retained for CLI callers).
- `get_citation_label()` (default `"Textbook"`), `get_runtime_dir()`
  (`RUNTIME_DIR` override, defaults to repo-root `./runtime`).
- pgvector/embedding: `get_embedding_dim()`
  (default 3072), `get_embedding_model()` (default `text-embedding-3-large`),
  `get_supabase_db_url()`.
- Neo4j: `get_neo4j_uri/username/password/database()` + `neo4j_configured()`
  (True only when all four vars are set).
- Reranker: `rerankers_enabled()`, `get_reranker_model()`.
- Apollo grounding: `interaction1_enabled()` reads `INTERACTION1`, default off;
  gates whether a session's grounding bundle is BUILT
  (`apollo/conversation/session-init`).
- Grounding: `interaction2_enabled()` — default OFF; gates whether the Apollo
  grading path consumes a session's course-grounding bundle
  (`apollo/conversation/handlers/done`). Independent of `INTERACTION1`, which
  only gates whether that bundle is BUILT.
- Apollo concept scope: `interaction_concepts()` parses `INTERACTION_CONCEPTS`
  into a normalized concept-slug allowlist, and
  `interaction_allowed_for_concept(slug)` applies it to interaction features.
- Apollo remediation: `interaction3_enabled()` reads `INTERACTION3`, default off.
- Apollo Hoot-assist grading cap: `interaction5_enabled()` reads `INTERACTION5`,
  default off; gates whether the grading path credit-caps rubric nodes a Hoot
  lookup aside explained for the student (`apollo/conversation/handlers/done`).
  Same truthy parsing as `interaction1/2/3`.
- Apollo wrongness ladder: `wrongness_level()` reads `APOLLO_WRONGNESS_LEVEL` as
  an ORDINAL clamped to 0-4, default 0 (P3.2 spec §2.6). Absent, empty, or
  non-numeric reads as 0; out-of-range clamps rather than raising. Unlike the
  `interaction*` booleans this is NOT read at the feature's call site — its only
  caller is `apollo.overseer.wrongness.effective_wrongness_level`, which applies
  `interaction_allowed_for_concept` on top. See
  [apollo/overseer/wrongness](../apollo/overseer/wrongness.md).
- Apollo node judge: `apollo_node_judge()` reads `APOLLO_NODE_JUDGE` and returns
  `NODE_JUDGE_JEV` (`"jev"`, stripped + casefolded match) or `NODE_JUDGE_GPT`
  (`"gpt"`) for absent/empty/anything else — a typo never switches the grader.
  Read at the Done call site (`apollo/conversation/handlers/done`).
  `apollo_node_judge_jev_course_ids()` parses the comma-separated positive
  integer allowlist `APOLLO_NODE_JUDGE_JEV_COURSE_IDS` (blank/junk ignored), and
  `apollo_node_judge_for_course(course_id)` selects Jev when either the global
  flag is `jev` or that course is allowlisted. Other courses remain on GPT.
  `get_jev_api_key()` reads `JEV_API_KEY` (empty when unset) for
  [apollo/overseer/jev-node-judge](../apollo/overseer/jev-node-judge.md).
- Apollo stages ([apollo/stages](../apollo/stages/_index.md)); every switch is
  off when blank and read per call. The two authoring getters have no caller
  yet; the rest are live.
  - `apollo_stages_tables_ready()` (`APOLLO_STAGES_TABLES_READY`): the latch
    "the stage tables exist in this database". Set by a human after applying the
    migration.
  - `apollo_stages_course_ids()` / `apollo_stages_enabled_for_course(id)`
    (`APOLLO_STAGES_COURSE_IDS`): enabled = latch AND listed.
  - `apollo_stages_authoring_course_ids()` /
    `apollo_stages_authoring_enabled_for_course(id)`
    (`APOLLO_STAGES_AUTHORING_COURSE_IDS`): enabled for the course AND listed.
  - `apollo_stages_generated_practice_only(id)`
    (`APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS`): listed only.
  - `apollo_stages_authoring_daily_usd_cap()` → `Decimal`
    (`APOLLO_STAGES_AUTHORING_DAILY_USD_CAP`), default `5.00`; a negative,
    non-finite or unreadable value falls back to it and is logged once.
  - `apollo_reasoning_grading_for_course(id)`
    (`APOLLO_REASONING_GRADING_COURSE_IDS`): listed only, no latch.
  - `APOLLO_STAGES_ENV_NAMES` lists all six; the test conftests delete them from
    the environment.

## Data flow

Getters read `os.getenv` with typed defaults; `RequestConfig.from_env()` seeds
subject/citation/runtime-dir once per request. `_WIRE` (from `RETRIEVAL_WIRE_LOG`)
gates a one-time subject log line.

## Invariants & gotchas

- Prefer `RequestConfig` over the module-global subject state for anything
  request-scoped — the globals are process-wide and not concurrency-safe.
- `get_embedding_dim()` must match the model used at index time (halfvec HNSW
  index dimensionality); mismatches break retrieval.
- `INTERACTION_CONCEPTS` is comma-separated, with each slug stripped and
  casefolded. Unset, empty, and whitespace-only values produce an empty
  allowlist, which means no concept restriction and preserves existing behavior.

## Env flags

`RETRIEVAL_WIRE_LOG`, `RUNTIME_DIR`, `TEXTBOOK_SUBJECT`, `CITATION_LABEL`,
`EMBEDDING_DIM`, `OPENAI_EMBEDDING_MODEL`,
`SUPABASE_DB_URL`, `NEO4J_URI`/`NEO4J_USERNAME`/`NEO4J_PASSWORD`/`NEO4J_DATABASE`,
`RERANKERS_ENABLED`, `RERANKER_MODEL`, `INTERACTION1`, `INTERACTION2`, `INTERACTION3`,
`INTERACTION5`, `INTERACTION_CONCEPTS`, `APOLLO_WRONGNESS_LEVEL`, `APOLLO_NODE_JUDGE`,
`APOLLO_NODE_JUDGE_JEV_COURSE_IDS`, `JEV_API_KEY`, `APOLLO_STAGES_TABLES_READY`,
`APOLLO_STAGES_COURSE_IDS`, `APOLLO_STAGES_AUTHORING_COURSE_IDS`,
`APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS`,
`APOLLO_STAGES_AUTHORING_DAILY_USD_CAP`, `APOLLO_REASONING_GRADING_COURSE_IDS`.

**Retired flag names — never reuse:** `APOLLO_MISCONCEPTION_DETECTOR`,
`APOLLO_MISC_STRUCT_COKEY`, `APOLLO_EMERGENT_MISCONCEPTIONS`,
`APOLLO_EMERGENT_MAP_CAPTURE` have had zero code readers since the detector was
deleted, but are still set to `1` on Railway staging (2026-07-10). A human must
delete them before `APOLLO_WRONGNESS_LEVEL >= 1` is set anywhere.

## Related

`http-server` (builds a `RequestConfig` per `/ask`); `rag-pipeline/hybrid-search`
(consumes embedding + Neo4j getters).
