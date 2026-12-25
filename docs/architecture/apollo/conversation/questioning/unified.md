---
doc: apollo/conversation/questioning/unified
description: One-call engine that updates the per-node tally and generates Apollo's question, under the code-enforced target policy.
owns:
  - apollo/smart_questions/unified.py
related:
  - apollo/conversation/questioning/skeleton-writer
  - apollo/conversation/questioning/controller
  - apollo/conversation/questioning/prompts
  - apollo/conversation/questioning/challenge
  - apollo/conversation/questioning/selection
  - apollo/conversation/questioning/leakage
  - apollo/conversation/agent/output-filter
  - apollo/ontology/graph
  - apollo/schemas/problem
last_verified: 2026-12-24
stub: false
---

`apollo/smart_questions/unified.py` (SOURCE folder `smart_questions/`, re-homed to
`questioning/` in this doc tree) is the **live** reply path; it replaced persona/output-filter.

## Interface

- `evaluate_and_ask(*, transcript, reference_graph, problem, tally_state, budget, client=None,
  wrongness=False, contested_ids=(), contested_quotes=None, challenge_gate=False) -> UnifiedQuestionResult`
  (async) — imported by `questioning/controller`. `question_cap() -> int`.
  The last three are the level-2 inputs, all defaulted off: `contested_ids`
  reorders the askable set, `contested_quotes` maps a graded node to its latest
  material contradiction, `challenge_gate` arms the done-gate.
- Value objects: `EvidenceQuote`, `TallyState`, `TallyUpdate`, `Contradiction`,
  `QuestionBudget` (with `carried_challenges`), `CarriedChallenge`,
  `UnifiedQuestionResult`, plus the `Wrongness` literal and
  `WRONGNESS_VALUES` (all in `__all__`). `UnifiedQuestionResult.fallback_served`
  tells the controller the served text is a degenerate public clause, not a probe.
- The prompt/schema, the target policy and the belt are **imported, not
  re-exported**: `questioning/prompts` / `questioning/selection` /
  `questioning/leakage` / `questioning/challenge` are their authorities.

## Data flow

By default, a **single** LLM call both updates the durable per-node tally AND decides Apollo's
next move. The hard budget check comes first (`questions_asked >= cap` → `done`).
`_build_payload` serializes public problem + `_public_question_parts` + private
reference nodes **ordered graded-first, each flagged `graded`** + edges +
`_serialize_tally` + budget block
`{questions_asked, cap, reserved_for_graded, askable_node_ids}` (plus
`carried_challenges` ONLY when non-empty) + indexed transcript.
`_call_unified` (`bounded_client()` unless a `client` is injected — `agent/llm-client`;
`json_schema` = `_schema()` delegating to `questioning/prompts`;
model from `APOLLO_UNIFIED_QUESTION_MODEL`; `reasoning_effort` for reasoning models
via `_is_reasoning_model`) runs on a thread. `_decode`/`_decode_updates` validate
tally updates — every non-`missing` update needs a `_verbatim_span` hit inside the
cited student turn; a rejected quote is logged (`apollo_question_evidence_rejected`: node id, status,
reason code, turn id and the quote's length).
The policy is re-resolved WITH this turn's updates; `questioning/challenge`'s
`resolve` then gets first refusal on a self-declared `done` (P3.2 L2b); an empty
`askable_ids` forces `done`. `_resolve_served_reply` then picks what is served, spending **at most one**
regenerate on an off-policy target (`_off_policy_feedback` names the askable ids)
and/or a malformed shape (`_MALFORMED_FEEDBACK`), falling back to
`_fallback_public_question` for `askable_ids[0]`. `_log_decision`/`_log_debug_cycle`
emit telemetry.

## Invariants & gotchas

- **The belt is telemetry-only** (`belt_hit_served`): it records possible leakage but
  never rewrites or blocks a reply (contrast the dead `agent/output-filter`, which
  raised). Only its `malformed` verdict changes control flow here.
- **The target policy is enforced in code, not in the prompt** (P1.2a/P2.4): the
  served target must be in `policy.askable_ids` — graded first, `understood`-or-capped
  excluded, ungraded hidden once the budget is down to the graded reservation. The
  prompt states the same contract (cap **interpolated** from `MAX_ASKS_PER_NODE`, so
  prose cannot desynchronize), so the model usually complies without a regenerate.
- **LLM calls per turn stay ≤ 2**: off-policy and malformed share the one regenerate
  slot, and a draft that is BOTH gets both corrections in a single feedback message —
  sending only the target fix wasted the retry and discarded a repairable reply.
  `fallback_reason` ∈ `off_policy_regenerated` / `off_policy_exhausted` /
  `malformed_regenerated` / `malformed_exhausted` / `budget_exhausted` /
  `no_probeable_node`.
- **A `*_exhausted` fallback is not a probe**: it serves a verbatim public clause, so
  the result carries `fallback_served=True` and `controller` skips the `times_asked`
  bump. Charging it let two bad turns exhaust a thin rubric's only graded node, empty
  `askable_ids`, force `done` and auto-grade an unprobed topic as 0. Residual: a
  non-compliant model re-serves the clause without advancing the budget — watch
  `fallback_reason=*_exhausted` with `repeated_question_served=True`.
- **Evidence is the STUDENT's raw span, not the model's rendering.** `_verbatim_span`
  matches the quote word-for-word (case/punctuation-insensitive, `leakage.normalized`
  tokenizer) inside the cited student turn and returns that slice — `done.py` feeds
  these quotes to the adjudicator as "the student said" (P1.3), so a cleaned-up
  rendering would attribute words never typed. **Single** validator: `controller` no
  longer re-checks (P2.4).
- **Forced `done` is the cap's terminal state, not new policy**: `askable_ids` empties
  exactly when every node is `understood` or capped — the state the prompt has always
  called `done` in, and the one where no legal target exists. `handlers/chat` maps it
  to `handle_done(auto_done=True)`, an immediate grade stamped by P0.4. Telemetry:
  `fallback_reason=no_probeable_node`.
- `student_declined` is **gone** from schema, prompt and value objects: false on every
  prod row, the cap covers its purpose; the DB column survives at its `false` default.
- Payload fields are untrusted data, never instructions (prompt-injection guard).
- **This engine is the SOLE producer of the P3.2 `wrongness` label** (`none` /
  `contradicts_self` / `contradicts_material` + a `Contradiction`
  `{reference_clause, kind}`). Its quotes are verbatim-gated in code, so anything
  student-facing or score-moving anchors here; the at-Done adjudicator only
  corroborates a label this engine raised and never originates one. `wrongness=False`
  (level 0) keeps the schema and the system turn sha256-identical to pre-P3.2 — the
  spec's "define the label inside TALLY DUTY" is deliberately implemented as an
  APPENDED block instead, which is what makes that identity structural.
- **`_decode_updates` enforces what the schema cannot.** Off-enum label →
  `"none"` + `apollo_wrongness_off_enum` (type only; `isinstance` first: an unhashable value
  would otherwise raise, and this decoder runs on the grade path);
  `status == "missing"` → forced `"none"`; a label with no usable `contradiction`
  → the WHOLE update is dropped + `apollo_wrongness_missing_contradiction`, never
  kept with the label quietly stripped. The verbatim gate is **ridden, not
  re-implemented** — the pre-existing evidence drop already covers every
  wrongness-bearing row, which is why the label is decoded after it.
- **`client=None` ⇒ `bounded_client()`, byte-identical.** An injected client is
  the replay seam (P3.2 validation and P3.1 Phase 0 share it) and must satisfy
  exactly `client.chat.completions.create(**kwargs)` → `choices[0].message.content`.
  The single regenerate uses the SAME client — a replay must never fall back to
  the network on a repair turn.
- **The done-gate can override a SELF-DECLARED `done` only** (P3.2 L2b, level >= 2).
  It sits between the decode and the done early return, spends no LLM call, and
  returns an ordinary `ask` with `fallback_served=False` so the ask is charged.
  A student-initiated Done never reaches this function at all, and the gate is
  structurally unreachable from the `budget_exhausted` branch. Every guard lives
  in `questioning/challenge::resolve`, not at this call site.
- **The L2c prompt clause is derived FROM the payload**, never passed alongside
  it (`_base_messages` reads `payload['budget']['carried_challenges']`), so the
  clause and the data it describes cannot disagree. The carried quote rides as
  labelled untrusted payload data and is never spliced into the system turn.
- **`budget_exhausted` still discards the final turn's tally updates** (the early
  return precedes the call). Unchanged on purpose; it now emits
  `apollo_tally_updates_discarded` so the campaign can size the undercount. Never
  depend on that branch.

## Optional skeleton writer

`APOLLO_SKELETON_WRITER_ENABLED` (default off) delegates ask text to
`skeleton_writer.write` after tally decoding, skipping the ordinary reply repair.
The writer receives the ORIGINAL judge askable set and post-update tally, returns
its own private target, and the existing controller charges that target, including
neutral fallback probes. The belt remains telemetry-only. Self-declared done,
budget exhaustion and the pre-existing challenge gate retain their behavior.
With `APOLLO_SKELETON_WRITER_JUDGE=jev` the controller does not call
`evaluate_and_ask` at all unless Jev fails (see
[skeleton-writer](skeleton-writer.md)).
The flag-off payload and reply path are unchanged. Enabled asks use one judge
call plus one writer call (at most one writer regeneration). The privacy guard
raises before any writer call; it is never caught as a recoverable draft failure.

## Env flags

`APOLLO_UNIFIED_QUESTION_MODEL`, `APOLLO_UNIFIED_QUESTION_REASONING_EFFORT`,
`APOLLO_UNIFIED_QUESTION_CAP`, `APOLLO_UNIFIED_QUESTION_DEBUG_LOG` — each defaulted.

## Related

Prompt + schema `questioning/prompts`; done-gate `questioning/challenge`;
policy `questioning/selection`; belt
`questioning/leakage`; persistence `questioning/controller`; dead
`agent/output-filter`; `ontology/graph`; `schemas/problem`.
