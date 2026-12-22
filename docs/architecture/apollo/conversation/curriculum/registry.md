---
doc: apollo/conversation/curriculum/registry
description: Filesystem-backed subject/concept authoring registry and the single authority on the on-disk concept-pack schema.
owns:
  - apollo/subjects/__init__.py
  - apollo/subjects/calculus_2/__init__.py
  - apollo/subjects/fluid_mechanics/__init__.py
  - apollo/subjects/macroeconomics/__init__.py
related:
  - apollo/conversation/curriculum/db
  - apollo/conversation/parser/parser-llm
  - apollo/persistence/models
last_verified: 2026-12-22
stub: false
---

`apollo/subjects/__init__.py` defines the filesystem-backed subject+concept pack
shape. The subject `__init__.py` files are package-marker glue that ride here.

## Interface

- `load_concept(subject_id, concept_id) -> ConceptDefinition`.
- `list_subjects() -> list[str]`, `list_concepts(subject_id) -> list[str]`.
- Pydantic models `ConceptDefinition`, `CanonicalSymbols`, `SolverHints`,
  `ForbiddenNamedLaws` (+ `all_terms()`); `ConceptNotFoundError`.

## Data flow

`load_concept` reads a concept pack from
`apollo/subjects/<subject>/concepts/<concept>/` — `canonical_symbols.json`,
`normalization_map.json`, `parser_prompt_template.md`, `solver_hints.json`,
`forbidden_named_laws.json` (optional), and `problems/` — into a `ConceptDefinition`.
`_concept_dir` builds the path off `_SUBJECTS_ROOT` (the package dir).

Private course authoring packs use the same `concepts/<concept>/…` schema but
live outside the public repository. `scripts/seed_apollo_concept_registry.py
--pack-dir` is their validated FS→DB bridge; the learner-model seeder accepts
the same external folder for its follow-on projection.

An external problem may include an authoring-only top-level answer check:
`{"answer_check": {"value": <finite number>, "helpers": [<equation string>,
...]}}`. `helpers` is required but may be empty. The seeder validates this exact
shape, deep-copies the problem, appends the helper and target-answer equations,
adds helper ids to procedure steps' `uses_equations`, and requires gate 9 to
return `PromotionVerified`. The original graph must independently pass its
applicable gates. Neither `answer_check` nor the temporary equations is written
to `app.problems`; packs without it retain the existing validation behavior.

## Invariants & gotchas

- **AUTHORING-ONLY at runtime.** The live selection/loader path is
  `curriculum/db` reading `app.concepts`; `scripts/seed_apollo_concept_registry.py`
  walks these on-disk packs and projects them into `app.concepts` (the FS→DB
  bridge — it does its own filesystem walk, not `load_concept`). The registry
  module is not on the live request path, but its `ConceptDefinition` + pydantic
  sub-models are the **shared shape** that `curriculum_db.load_concept_definition`
  reconstructs from DB rows and that `parser/parser-llm` consumes as a type.
- **Concept-pack JSON authority (R6):** the per-concept JSON packs +
  `parser_prompt_template.md` + `problems/problem_NN.json` + `AUTHORING.md` are
  authoring DATA (not `.py`), outside the ownership bijection but authored and
  described HERE. This doc is the single authority for the on-disk concept-pack
  schema; the database/domain docs and the seed script cross-link here rather than
  redefining it.
- **No course content in the public repository.** Problems, node graphs,
  textbook text, fetched pages and other course-specific authoring data belong
  in external packs. Only generic schemas, loaders, seeders and synthetic test
  fixtures belong here.
- **`intermediate_micro` is a course-pinned slug with no directory here.** Its
  pack lives outside the repository. The seed scripts put that slug only into
  the course `econ-50-intermediate-microeconomics` and refuse any other subject
  there (`platform/ops-seed-scripts`), so an external pack for that course must be
  seeded with `--subject-slug intermediate_micro`.
- `ForbiddenNamedLaws.all_terms()` unions four lowercased lists (named laws,
  concepts, domains, units) — consumed by the now-vestigial output-filter pre-filter.

## Related

Runtime loader `curriculum/db`; type consumer `parser/parser-llm`; DB projection
target `persistence/models` (the `Concept` model).
