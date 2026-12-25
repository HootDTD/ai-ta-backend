---
doc: platform/ops-seed-scripts
description: The one-shot Apollo/data seeder CLIs (including the Andes map classroom importer), the web-textbook ingest CLI, the step-script writer CLI and the model-written-problem CLI, run manually via python -m scripts.<name>
owns:
  - scripts/seed_apollo_concept_registry.py
  - scripts/seed_apollo_learner_model.py
  - scripts/seed_canon_projection.py
  - scripts/seed_premade_concepts.py
  - scripts/seed_andes_classroom.py
  - scripts/ingest_web_textbook.py
  - scripts/apollo_write_step_scripts.py
  - scripts/apollo_stage_problems.py
related:
  - apollo/persistence/models
  - apollo/knowledge-graph/canon-projection
  - apollo/provisioning/concept-match
  - database/models
  - knowledge/web-textbook-ingestion
  - apollo/stages/script_writer
  - apollo/stages/authoring/pull
last_verified: 2026-12-24
stub: false
---

# platform/ops-seed-scripts — one-shot data seeders

Non-imported ops tools grouped into one doc (R3): all eight are idempotent CLIs
run manually (`python -m scripts.<name>`), never on the runtime or CI path.

## Interface

- **`seed_apollo_concept_registry.py`** — upserts `app.concepts` +
  `app.problems` (concepts keyed by `(course_id, subject_slug, slug)`, problems by
  `(course_id, concept_id, problem_code)`). **The prerequisite** for the other
  Apollo seeders. It never creates a course, and a refused course or pack exits 2
  with nothing written. Two sources:
  - **In-repo registry** (`apollo/subjects/<subject>/concepts/…`). A bare run is
    the legacy walk: every subject that is not course-pinned goes into
    `MIN(app.courses.id)`. `--subject-slug <dir>` narrows to one subject and
    `--course-id <id>` names its course (`--course-id` alone is refused).
  - **External pack**, the only route for real course material. `--pack-dir`
    reads one subject folder (`concepts/<concept>/…`) outside the checkout and
    requires an existing `--course-id`; `--subject-slug` sets the stored slug
    (default: folder name) and `--expect-course-slug` guards against a mistaken
    id. Every problem passes the production Problem schema, reference-graph
    validation and all promotion gates before a write can begin. Failures are
    aggregated, and `--dry-run` validates and prints the plan without upserting.
    A problem that intentionally omits its graded answer equation may supply the
    authoring-only top-level `answer_check` object described by the registry
    schema; the seeder verifies an augmented copy through gate 9 and never
    persists that object or its equations.

  **Course pins** apply to both sources. A slug in `_COURSE_PINNED_SUBJECTS`
  (`intermediate_micro` → course slug `econ-50-intermediate-microeconomics`) goes
  only into that course, and that course takes no other subject
  (`check_course_pin`, spelling-insensitive via `norm_slug`), so the bare walk is
  refused when it is the lowest course id. For in-repo subjects, rows of another
  subject that got there some other way are only logged
  (`seed_target_course_holds_other_subjects`).
- **`seed_apollo_learner_model.py`** — layers Layer-1 rows on top: writes
  `apollo_kg_entities` (concept/variable/reference-derived
  equations/conditions/simplifications/procedures, deduped by `canonical_key`) +
  `apollo_entity_prereqs`, and annotates each problem's `reference_solution` with
  `entity_key` + `declared_paths`. `--subject-slug`/`--concept-slug` select the
  scope; `--pack-dir` (requires `--search-space-id`) reads the same external subject folder and `--write-disk`
  optionally writes annotations back to that source JSON.
- **`seed_canon_projection.py`** — WU-3C1 `:Canon` rebuild CLI: reads Layer-1
  `apollo_kg_entities` and idempotently `MERGE`s `:Canon` Neo4j nodes via
  `apollo.knowledge_graph.canon_projection.project_canon`.
- **`seed_premade_concepts.py`** — registers a `concepts.json` into a course
  (reversed provisioning): upserts `app.concepts` by normalized slug
  (`concept_match.norm_slug`); **never writes problems**. Runs the same pin
  check first (`assert_course_accepts_subject`), on the subject and on the
  `--vocab-from-subject` source, raising `SeedTargetError`.
- **`seed_andes_classroom.py`** — reads external sanitized
  `andes-node-map/v2` JSON files, validates each converted problem through the
  production Problem + typed-reference-graph validators, and upserts one demo
  course, module-grouped concepts, tier-2 problems, and the named teacher/student
  memberships. Maps stay outside the repo; their analysis extras are retained in
  each problem's `payload_extra.andes`. `--dry-run` validates and prints the plan.

- **`ingest_web_textbook.py`** — crawls a web textbook (book index → chapter
  indexes → lessons), parses and indexes each lesson through
  `knowledge/web-textbook-ingestion`. `--course-id` is required (no default
  course; `--expect-slug` guards against the wrong one); `--chapters 4-9`
  filters; `--cache-dir` keeps raw pages (`manifest.json` + `raw/`) so a re-run
  or `--offline` does not hit the site; `--dry-run` parses without a database.
  **Cached pages never expire**: a re-run with the same cache cannot see site
  changes; pass `--refresh` to fetch every page again.
  Polite fetch: one request per `--delay` seconds, generic User-Agent,
  `robots.txt` fetched once per online run and honoured (rules for
  `course-material-indexer` or `*`; a 5xx answer means disallow, a 4xx means
  no rules). Needs `OPENAI_API_KEY` for embeddings.
  A lesson that fails to fetch or index is reported (`SKIPPED` / `FAILED`) and
  the run continues; any indexing failure makes the exit code 1. A changed
  lesson whose embedding fails stays hidden (pending) until a re-run succeeds.
  A full-book run lists lessons the table of contents no longer links
  (`VANISHED`); it never deletes.
- **`apollo_write_step_scripts.py`** — `write` (paid model calls),
  `mark-unusable` or `confirm-material` (shows a script's course-material values;
  `--sha` from that listing records them as confirmed) over one course (`--course-id`, required `--expect-slug`; a
  refusal exits 2 with nothing written). `--dry-run` lists the problems with no
  model or embedding call; `--max-usd` (default 5) stops the run; exit 1 when a
  problem ended in error. Selection and storage: `apollo/stages/script_writer`.
- **`apollo_stage_problems.py`** — `enqueue`, `list`, `pull`, `restore`,
  `retire-course`, `preflight`, `documents` over one course, with the same course
  guard.
  Order for retiring a course and the queries: `apollo/stages/authoring/pull`.
  `compare` takes no course or database and makes paid calls:
  `apollo/stages/authoring/compare`.

## Data flow

Registry → learner-model → canon-projection is the dependency order; each reads
what the prior wrote. Postgres targets are `app.concepts`/`app.problems`/
`apollo_kg_entities`/`apollo_entity_prereqs`; the canon seeder additionally
writes Neo4j `:Canon` nodes.

Course content—including problems, concept graphs, textbook text and fetched
pages—belongs outside this public repository. A conventional local checkout
may use ignored `course-packs/` and `textbook-cache/` directories, but the
external pack seeder intentionally refuses any path that resolves inside the
git checkout; point it at storage beside the checkout instead.

## Invariants & gotchas

- **All eight are idempotent** — re-running updates existing rows / re-MERGEs the
  same nodes with no duplicates.
- An external registry seed is course-explicit and fail-closed: the course id,
  name and slug are logged before writes, an unknown id is rejected, and pack
  validation uses no database- or LLM-dependent gate (there are no skipped
  promotion gates in the current API). The unmodified problem still passes all
  applicable gates before any authoring-only answer evidence is added to a deep
  copy for solve-and-compare verification.
- **A course-specific subject must be pinned.** The registry walk's default
  target is whatever course has the lowest id. Add a new single-course slug to
  `_COURSE_PINNED_SUBJECTS` (the slug only; its content stays external), then seed
  all three steps with the explicit id: registry
  `--pack-dir P --subject-slug S --course-id N`, learner model
  `--pack-dir P --subject-slug S --search-space-id N`, canon `--search-space-id N`.
  Course ids differ per environment (look the course up by slug first).
- **DB-13: `misc.*` misconception entities are NEVER seeded** by the
  learner-model seeder (the app-schema kind CHECK has no `misconception` kind).
- The canon projection is **always course-scoped** — with neither `--concept-id`
  nor `--search-space-id` it resolves a default `search_space_id =
  MIN(app.courses.id)` and passes it explicitly (the unscoped-refusal stays intact).
- `seed_premade_concepts` must not pre-seed problems: the authored-set upload path
  owns the problem bank, and duplicates would gate-8 reject the uploads.

## Env flags

Postgres via `--database-url`/`SUPABASE_DB_URL`; Neo4j via env only
(`Neo4jClient.from_env()`: `NEO4J_URI`/`NEO4J_USERNAME`/`NEO4J_PASSWORD`/
`NEO4J_DATABASE`).

## Related

`apollo/persistence/models` + `database/models` (the tables written),
`apollo/knowledge-graph/canon-projection` (the projection core),
`apollo/provisioning/concept-match` (`norm_slug`).
