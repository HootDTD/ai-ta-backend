---
doc: apollo/conversation/hoot-bridge-reference-answer
description: INTERACTION4 "ask Hoot" hint lane — stateless bridge from an Apollo chat turn into Hoot's scoped QA pipeline for one reference-question aside.
owns:
  - apollo/hoot_bridge/reference_answer.py
related:
  - apollo/conversation/handlers/intent
  - apollo/conversation/handlers/chat
  - apollo/conversation/handlers/done
  - apollo/conversation/session-init
last_verified: 2026-12-24
stub: false
---

# hoot-bridge-reference-answer — the "ask Hoot" hint lane

`apollo/hoot_bridge/reference_answer.py` answers a single mid-teaching
side-question ("wait, what IS a network effect?") through Hoot's own
scoped, citation-backed QA lane, without leaving the Apollo teaching turn.
Gated end-to-end by `INTERACTION4` (default OFF) plus the optional
`INTERACTION_CONCEPTS` concept-slug allowlist (brief:
`styx/plans/hoot-apollo-04-ask-hoot-hint-lane.md`). Live on prod Railway since
2026-07-30 (`INTERACTION4=true`, `INTERACTION_CONCEPTS=ethics`).

## Interface

- `is_enabled() -> bool` — reads `INTERACTION4` (truthy env var).
  `handlers/chat` combines it with
  `config.settings.interaction_allowed_for_concept(current_slug)` to gate an
  explicit `ask_hoot=true` request. Cheap: no heavy imports at module load, so
  checking the flag never pulls in retrieval/ai/DB machinery.
- `answer_reference_question(*, db, course_id, question, problem) ->
  ReferenceAsideResult` — the stateless compose. Raises on genuine failure
  (network/DB/LLM); never swallows an error into a fake "not found" result,
  so the caller's failure-vs-out-of-scope branches stay distinct.
- `ReferenceAsideResult(in_scope, text, citations)` — persona-free; the
  caller (`handlers/chat`) wraps this in Apollo's resume line.
- `MESSAGE_KIND_REFERENCE_ASIDE` / `ASIDE_MESSAGE_INTENT_TAG` /
  `MAX_ASIDES_PER_SESSION` — the response-envelope tag, the
  `TutoringMessage.intent` tag `handlers/done._full_transcript` excludes on,
  and the per-session aside cap (3), respectively.
- `ASIDE_COUNT_SESSION_METADATA_KEY` — the `TutoringSession.metadata_` key the
  running aside count is stored under. `handlers/chat` increments it (and
  reads it for the cap check); `handlers/done` reads it, unmodified, into
  `grading_provenance.reference_question_asides_used`. Defined here (not in
  either handler) so the two can't drift on the key name.

## Data flow

`answer_reference_question` composes, per call, with no bundle cache or
chat-turn persistence of its own (Apollo's `TutoringMessage` rows are the
only persistence, written by the caller):

1. `ai.main_ai.check_question_relevance(question, subject=…, current_topic=…)`
   — the graduated relevance guard (`rag-pipeline/prompts-parse-relevance`).
   `subject` comes from `_course_subject` (ladder: `Course.subject_name` →
   `Course.name` → global `get_subject_name()`; best-effort — a lookup failure
   degrades to the global fallback, never kills the aside) and `current_topic`
   from `_topic_hint` (concept slug + the FULL whitespace-normalized problem
   statement — the guard's best scope evidence, never truncated; `None` on
   malformed problems). Both are REQUIRED context: with neither, the guard
   classifies the bare question against the "course/textbook" placeholder and
   rejects in-scope questions on phrasing alone (2026-07-30 surveillance-tools
   bug). `relevance == "none"` short-circuits to an out-of-scope
   `ReferenceAsideResult` before any retrieval call — scope enforcement is
   never bypassed.
2. `ai.main_ai.extract_and_filter_keywords(query, subject=…)` (same resolved
   subject; best-effort; empty list on failure) feeds
   `retrieval.pipeline.retrieve_for_question` — the same
   hybrid-search + rerank + store-bias + pack_context lane `/ask` uses. It
   and step 3 run on the Walkthrough's read-only owner session
   (`apollo.stages.practice.citations._lookup_session`, see
   `apollo/stages/practice/sources-and-leaks`), not on the caller's `db`: the
   request runs as the student, who cannot read `app.uploads` or
   `app.provisioning_runs`. That session has no row security, so `course_id`
   (the tutoring session's) is the only wall between courses. It is closed
   before the solve call. The subject lookup in step 1 stays on `db`.
3. Leakage filter (`_excluded_document_ids` + `_filter_leaked_snippets`):
   drops any snippet whose `document_id` is a course-wide paired solution
   document (`ProvisioningRun.solution_document_id`). The aside passes no
   problem id: the current problem's paired solution is one of those
   documents, and the by-id path reads the problem row without a course
   filter.
   `material_kind` cannot do this — authored-set problem and solution docs
   both index as `"other"` — so `ProvisioningRun` is the only durable
   problem/solution pairing signal.
4. `ai.main_ai.parse_question` → `solve_with_bundle(...,
   system_prompt_override=apollo_aside_prompt(),
   unscored_fallback_limit=_UNSCORED_FALLBACK_LIMIT)` → `format_answer` →
   `_strip_trailing_citations_block`. Qualitative questions that
   `parse_question` rejects (its `ParsedTask.validate()` demands solver
   inputs; a conceptual question can yield none → ValueError) fall back to
   `ParsedTask(problem_type="conceptual", asked_outputs=[question])` instead
   of aborting — the already-built bundle always reaches the solver.
   `unscored_fallback_limit=5` opts this lane into `_prepare_solve_prompt`'s
   retrieval-ranked excerpt fallback when citation scoring rejects every
   snippet, and if the formatted text still comes back blank,
   `_fallback_answer_from_snippets` renders the top student-safe snippets
   verbatim (or `_NOT_FOUND_TEXT`) so a "successful" aside can never be an
   empty card. The override swaps Hoot's standalone-chat
   `tutor_prompt` for the compact aside refresher (`ai/prompts/apollo_aside.py`,
   `rag-pipeline/prompts-answer`): a mid-teaching-session lookup voice, no
   `## Answer`/Key-Takeaway/Check-Your-Understanding structure, one flowing
   spoken-tutor explanation that states each fact once (no narrator meta-
   references), closing by handing the student back to teaching. Same retrieval
   + solve lane and pinned `MAIN_MODEL`; only the system prompt differs.
   `format_answer` appends a trailing `Citations: [..], [..]` enumeration to
   every non-empty answer; `_strip_trailing_citations_block` removes that ONE
   trailing single-line block for the aside card only (the structured
   `citations` payload below carries the same markers as UI chips, so the
   in-text list is redundant here). The strip is a post-process on the returned
   text — `format_answer` is the shared Hoot-chat formatter and stays untouched,
   so Hoot chat keeps its in-text `Citations:` block byte-for-byte.
5. `_structured_citations` (a private copy of `server.py`'s
   `_structured_citations_from_bundle`, via `citations.formatter`) — kept
   local rather than imported from `server.py`, which this module must not
   route through (brief: no `/ask`, no `ai/router` wiring). The copy must stay
   identical to the server's: same namespaced store key (`upload:<id>` /
   `doc:<id>`, so a web document and an upload with one number never share
   metadata) and the same `source_url` / `section_locator` / `document_id`
   metadata, which is what turns a page-less web-textbook citation
   (`[Label, §8.2]`) into a chip that opens the section. A unit test compares the
   two builders' output on one bundle.

Every synchronous LLM call in this compose (`check_question_relevance` step 1,
`extract_and_filter_keywords` step 2, `parse_question` and `solve_with_bundle`
step 4) now runs via `await asyncio.to_thread(...)` (2026-08-04) — this whole
aside lane was previously invoked synchronously inside `handlers/chat`'s `async
def handle_chat`, so a slow ask-Hoot lookup blocked the event loop for every
other in-flight Apollo turn on the worker.

## Invariants & gotchas

- Every exception propagates uncaught — `handlers/chat` owns the "never a
  5xx, apology + fall through as a teaching turn" contract on failure; this
  module only returns gracefully for a **successful** out-of-scope or
  not-found outcome (still an aside, per the brief: "Out-of-scope ⇒ the
  aside says so, teaching resumes").
- `is_enabled()` must stay free of module-level heavy imports —
  `handlers/chat` imports it as one half of the flag-plus-concept gate; the
  retrieval/ai/DB imports live inside `answer_reference_question`.
- The bridge has no classifier entry. A normal typed turn never calls it;
  only the chat request's explicit `ask_hoot=true` flag can reach the caller's
  execution seam.
- Never routes through `server.py` (`/ask`, `_structured_citations_from_bundle`,
  `_prepare_router_context*`) or `ai/router` wiring — those are welded to
  Hoot chat sessions/bundle cache Apollo does not have.

## Related

Executed from and persisted by `handlers/chat`; excluded from
`handlers/done`'s adjudicator transcript; sibling entry point in
`session-init`.
