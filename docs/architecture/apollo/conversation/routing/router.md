---
doc: apollo/conversation/routing/router
description: apollo/api.py FastAPI /apollo router, the process-singleton Neo4j client, and apollo-wide exception-handler registration
owns:
  - apollo/api.py
  - apollo/__init__.py
related:
  - apollo/conversation/handlers/chat-stream
  - apollo/conversation/routing/errors
  - apollo/conversation/routing/auth-deps
  - apollo/conversation/agent/persona-reply
  - apollo/persistence/neo4j-client
  - apollo/provisioning/_index
  - apollo/stages/errors
  - apollo/stages/guards
  - apollo/stages/number-note
last_verified: 2026-12-24
stub: false
---

# routing/router — the /apollo APIRouter

`apollo/api.py` is the `APIRouter(prefix="/apollo")` mounted into `server.py`.
`apollo/__init__.py` is empty namespace glue that rides here (§4.0.7).

## Interface

- `router` — the `APIRouter`; `server.py` includes it and wires `close_neo4j_client` to shutdown.
- `get_neo4j_client() -> Neo4jClient | None` — process-singleton getter (FastAPI dep).
- `require_neo4j_client(...) -> Neo4jClient` — dep for KG-native routes; raises `KGUnavailableError` when the client is None.
- `close_neo4j_client()` — closes + clears the singleton (shutdown hook).
- `register_exception_handlers(app)` — installs every `apollo.errors` → JSON handler (incl. `EmptyAttemptError` → 409 `empty_attempt`, 2026-08-07).
- `GradingInProgressError` → 409 `grading_in_progress` (`grading_in_progress_handler`).
- `stage_error_handler` serves every `apollo.stages.errors.StageError`, registered once.
- Request models: `FromHootRequest`, `SessionCreateRequest`, `ChatRequest`,
  `NextRequest`. `SessionCreateRequest.stage` (1 to 5, optional) is passed to
  `init_session_direct` only when sent. `ChatRequest` is `{message: str, ask_hoot: bool = false}`;
  omitting `ask_hoot` preserves the ordinary teaching-turn contract. The
  blocking and streaming chat routes share it verbatim.
- `chat_stream(...) -> StreamingResponse` — the 2026-08-23 B.1 Tier 1 sibling of
  `chat`. Adds `Depends(get_turn_session_opener)` (the DETACHED turn's own DB
  session) and is the only route that `await db.rollback()`s its gate session
  (after the stage guard, so a refusal is a real status),
  so a streaming turn holds one pool slot, not two. Event contract + the
  disconnect invariant: `handlers/chat-stream`. The blocking `chat` route is
  UNCHANGED and stays the fallback / kill switch.

## Data flow

Route → handler → auth dep (owned by `routing/auth-deps`):

| Route | Handler | Auth dep |
|---|---|---|
| POST `/sessions/from_hoot` | `init_session_from_hoot` | user + course_member |
| POST `/sessions` | `init_session_direct` | user + course_member |
| GET `/sessions/{id}` | `handle_get_session` | session_owner |
| POST `/sessions/{id}/chat` | `handle_chat` (`message` + optional `ask_hoot`) | session_owner |
| POST `/sessions/{id}/chat/stream` | `stream_chat_turn` over the same `handle_chat` (SSE) | session_owner |
| POST `/sessions/{id}/done` | `handle_done` | session_owner |
| POST `/sessions/{id}/retry` | `handle_retry` | session_owner |
| POST `/sessions/{id}/next` | `handle_next` (lazy import) | session_owner |
| POST `/sessions/{id}/restart_problem` | `handle_restart_problem` (lazy) | session_owner |
| POST `/sessions/{id}/end` | `handle_end` | session_owner |
| GET `/progress` | `handle_get_progress_detail` | user + course_member |
| GET `/concepts` | `list_course_concepts` (inline) | user + course_member |
| GET `/problems` | `handle_list_problems` | user + course_member |
| POST `/sessions/{id}/kg/{entry}/{challenge,paraphrase,skip}`, GET `.../trace` | `handle_*` (negotiate) | session_owner |
| GET `/teacher/classroom/{id}/heatmap`,`/struggles` | `mastery_heatmap`/`struggle_signals` | course_teacher |
| GET `/teacher/classroom/{id}/performance` | `class_performance` (projections/performance) | course_teacher |

Session-scoped routes inject the auth dep for its gate side-effect (401/403/404); only `done` reads the identity. Teacher classroom routes are teacher-gated (they expose every student's state).

### Stage guards (only while `APOLLO_STAGES_TABLES_READY` is set)

Each runs after the owner gate and before the handler, adding one query
(`apollo/stages/guards`). "Stage" means a session whose current attempt has a
stage row; "practised" and "withdrawn" are refusals of a stage 4 session.

| Route | Stage 1 to 3 | Stage 5 | Stage 4 refuses |
|---|---|---|---|
| `chat`, `chat/stream` | 409 `wrong_stage_route` | 409 | practised, withdrawn |
| `done` | 409 | `handle_exam_done` | practised, withdrawn, unless already graded |
| `retry`, `restart_problem` | 409 | 409 | practised |
| `next`, the four `kg` routes | 409 | 409 | nothing (`next` selection skips practised) |
| `end`, GET snapshot | unguarded | unguarded | unguarded |

With the latch on, `done` goes through `_done_by_stage`: a graded attempt on a
withdrawn problem is replayed by `apollo/stages/replay`, and after a successful
submit on a course that is on it awaits `topup_hook.request_topup`, whose
failure is logged and never changes the response. It then returns through
`stages/number_note.with_number_note` (`stages/number-note`).

## Invariants & gotchas

- **Neo4j is a process singleton, degraded-first**: `get_neo4j_client` never raises — a construction failure logs and returns None, and **there is NO negative caching**, so the next request retries fresh. KG-touching handlers degrade explicitly on None.
- **`ContextOverflowError` is registered lazily**: `register_exception_handlers` imports it from `apollo.agent.apollo_llm` inside the function to avoid a top-level circular import — see `agent/persona-reply` (it is only raised inside dead code).
- The router `include_router`-mounts three **provisioning** routers (authored-sets, problem-generation, concepts) owned by `provisioning/_index` — no double-ownership of `api.py`.
- It also mounts the practice router (empty today) and the Exam router (`POST /sessions/{id}/exam/message`, see [stages/exam/routes](../../stages/exam/routes.md)) from `apollo/stages/`.
- **The blocking chat route catches what has no registered handler**, logs
  `apollo_chat_turn_failed` with the error's class, kind and frames only, and answers the
  web server's own plain `Internal Server Error` 500.
- **The infrastructure 503 bodies (`coverage_grading_failed`, `kg_unavailable`,
  `resolution_unavailable`, `transcript_audit_unavailable`) carry the code, a
  fixed message and `stage` only**: do not return provider error text.
- **Apollo-WIDE surface**: exception-handler registration covers grading/KG/provisioning error classes, and the Neo4j singleton serves every KG-touching handler across all apollo sub-domains — not conversation-only.

## Related

Error semantics live in `routing/errors`; auth deps in `routing/auth-deps`; the Neo4j driver in `persistence/neo4j-client`; the mounted teacher routers in `provisioning/_index`.
