---
doc: apollo/conversation/curriculum/registry
description: Filesystem-backed subject/concept authoring registry and the single authority on the on-disk concept-pack schema.
owns:
  - apollo/subjects/__init__.py
  - apollo/subjects/calculus_2/__init__.py
  - apollo/subjects/fluid_mechanics/__init__.py
  - apollo/subjects/intermediate_micro/__init__.py
  - apollo/subjects/macroeconomics/__init__.py
related:
  - apollo/conversation/curriculum/db
  - apollo/conversation/parser/parser-llm
  - apollo/persistence/models
last_verified: 2026-12-21
stub: false
---

`apollo/subjects/__init__.py` is the filesystem-backed subject+concept registry —
the **authoring source of truth**. The four subject `__init__.py` files are
package-marker glue that ride here.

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
- **`intermediate_micro` is a course-pinned subject** (ECON 50, EconGraphs
  consumer theory: 8 concepts × 3 problems). The registry and premade-concept
  seed scripts refuse to put it anywhere but the course with slug
  `econ-50-intermediate-microeconomics`, and refuse any other subject there
  (`platform/ops-seed-scripts`). Its packs hold themselves to the upload bar:
  `apollo/provisioning/tests/test_lint_intermediate_micro.py` runs every problem
  through the production schema and all nine promotion gates and requires gate 9
  to verify the stated answer. Authoring rules that test enforces or that the
  lint implies: symbols are underscore-free textbook names (`x1`, `p2`, `m`,
  `MRS`); the Lagrange multiplier is `lam` (`lambda` does not parse) and the
  budget-line slope is `slopeBL`; a symbol named in a `condition`'s text or in a
  simplification's `transformation` counts as known, so unknowns are written in
  words there; a display-only equation still contributes its symbols unless it
  is unparseable (function notation such as `L(x1, x2, lam) = …`). Fairness
  rules (the seeder declares ONE path over every node, so there is no alternative
  route): the problem text names the method the reference grades and asks for
  every graded condition, and states the sign convention for any signed answer
  (the grader's sign gate fails a sign-reversed equation). The test also keeps
  single-word forbidden terms (all the pre-filter can match) out of the
  concept's own problem texts, keeps every
  misconception trigger phrase below the 0.9 token-set match against the
  reference wording (an order-only phrase such as an inverted ratio would tag
  correct teaching), and checks that `REVIEW.md` (the generated reading copy)
  carries every problem's statement and final answer as they stand in the JSON.
- `ForbiddenNamedLaws.all_terms()` unions four lowercased lists (named laws,
  concepts, domains, units) — consumed by the now-vestigial output-filter pre-filter.

## Related

Runtime loader `curriculum/db`; type consumer `parser/parser-llm`; DB projection
target `persistence/models` (the `Concept` model).
