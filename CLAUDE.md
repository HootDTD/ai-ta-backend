# AI-TA Backend

Python/FastAPI backend powering Hoot's intelligent tutoring system. Combines RAG, hybrid search (pgvector + PostgreSQL full-text search), and LLMs to deliver citation-backed answers grounded in course materials.

> This repo is part of the Hoot AI-TA workspace. If a workspace-level
> `CLAUDE.md` wasn't loaded (session opened inside this repo), read
> `docs/shared-architecture/README.md` for the full cross-repo doc map.

## Doc tree — navigate docs first, code second

`docs/architecture/` is a **hierarchical** tree: `architecture/<domain>/<module>.md`
leaf docs, each owning **explicit repo-relative paths** (1-2 source files), routed
by a per-domain `_index.md` and a thin root `_overview.md`. Reading protocol:
CLAUDE.md → `docs/shared-architecture/README.md` → domain `_index.md` → 1-3 leaves
(≤4 hops, ≤~500 doc-lines; resolve any source file to its owning leaf via
`docs/index.json`). Never read source to understand the system — only to change it.

Domains: `apollo/_index.md` (sub-indexed: conversation, ontology, knowledge-graph,
resolution, solver, overseer, grading, projections, persistence, learner-model,
schemas, provisioning), `rag-pipeline/`, `chats/`, `knowledge/`, `platform/`,
`reports/`, `indexing/`, `database/`, `campaign/`.

Cross-repo shared docs live in `docs/shared-architecture/` (README router,
conventions, security, supabase, data-flow, branching, admin-setup, product-context).

**Drift contract:** before editing a source file, resolve and load its **owning
leaf** (via `docs/index.json` or the domain `_index`) — `owns` declares **explicit
repo-relative paths**, not globs. Ownership is a machine-checked **bijection** (every
non-test source file maps to exactly one leaf); the `docs` CI job fails the PR on an
uncovered, double-owned, dangling, or owns∩exclude-colliding file, a broken
`related:` id, a stale `_index` table, or an owned-file change with no
`last_verified` bump. Cross-cutting invariants live in the domain `_index` — change
them there, once. After editing, reconcile the owning leaf in the SAME commit and
bump `last_verified`. Stale docs are worse than no docs.

## Architecture

- **QA entry point** (`_ask_pgvector` in `server.py`): Handles live `/ask` requests. `ai/orchestrator.py` is a legacy path used for evals, not live traffic
- **Main AI** (`ai/main_ai.py`): LLM-based QA with structured JSON responses
- **Retrieval** (`retrieval/`): Hybrid search → query expansion → reranking → context packing
- **Indexing** (`indexing/`): Layout-aware PDF extraction, OpenAI `text-embedding-3-large` embeddings stored in pgvector
- **Vision** (`ai/vision.py`): Image transcription (`VISION_MODEL`, default `gpt-4o-mini`; Tesseract fallback only if `pytesseract` is installed)
- **Knowledge** (`knowledge/`): Knowledge store CRUD and organization
- **Reports** (`reports/`): PDF generation for teacher analytics
- **Auth** (`auth.py`): Supabase JWT validation and course membership enforcement
- **Chats** (`chats/`): Chat session/turn management with memory summarization
- **Database** (`database/`): SQLAlchemy async models, session management, migrations

## QA Pipeline (Data Flow)
1. Student submits question + optional images
2. Vision module transcribes images; keywords extracted
3. Scope is enforced by the tutor prompt and the `not_relevant` short-circuit in `ai/main_ai.py`; the separate relevance guard runs only on Apollo's Ask Hoot aside and the legacy orchestrator
4. Retrieval-mode orchestrator (always on): classifies each turn
   NONE / AUGMENT / FRESH against the session's cached bundle — NONE answers from
   cache (skips steps 5–7 and snippet scoring), AUGMENT runs a reduced top-up merged
   with the cache, FRESH is the full pipeline. Fails open to FRESH.
   Details: `docs/architecture/rag-pipeline/_index.md` (router-mode / router-wiring).
5. Hybrid retrieval: pgvector semantic + PostgreSQL FTS lexical + query expansion
6. Reranking: importance scoring, relevance thresholding, duplicate removal
7. Context packing: snippet assembly, citation markers, token budget management
8. LLM generates answer with citation markers like [Textbook, p. 123]
9. Citations formatted and returned

## Key Tech Decisions
- Vector search: pgvector (PostgreSQL). Do not introduce other vector stores.
- LLM: the solver model is pinned in `config/models.py` (`MAIN_MODEL = gpt-5.1`, `MAIN_REASONING_EFFORT = low`) — changing it is a code change + deploy, not an env var.
- Database: Supabase PostgreSQL + pgvector, async via SQLAlchemy + asyncpg
- Deployment: Railway (GitHub integration; prod deploys `main`, staging deploys `staging`; Procfile defines web + worker processes). Heroku is abandoned — do not re-wire it.

## Environment
Config via `config/settings.py`. Copy `.env.example` to `.env` for required variables.

## Common Commands
```bash
pip install -r requirements.txt
python server.py                    # Start dev server (port 8000)
pytest -v --tb=short                # Run all tests (tests/, apollo/, campaign/)
pytest tests/test_retrieval.py -v   # Run specific test module
```

## Coding Standards
- Keep each retrieval pipeline stage independent and independently testable
- All new features must include unit tests using the shared conftest harness (env fixtures + Testcontainers Postgres for DB paths; see tests/conftest.py)
- Use comprehensive debug logging for any pipeline stage
- Return structured JSON responses from the LLM layer — never raw text

## What NOT To Do
- Never modify .env files or commit secrets
- Never push directly to main — always use a feature branch. `main` is the pilot release branch: it moves only via staging→main promotion PRs and `hotfix/*` PRs (see `docs/shared-architecture/branching.md`)
- Never bypass scope enforcement (the tutor prompt's scope rule, the `not_relevant` short-circuit, and Ask Hoot's relevance guard) — it is a core product requirement
- Never install new packages without confirming with me first
- Never remove or bypass citation marker generation — citations are non-negotiable
- Do not change the hybrid search fusion logic without running the full retrieval test suite first
