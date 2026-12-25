"""POST /apollo/sessions/{id}/chat — full teaching turn (V3).

V3 + Item #5: chat handler runs an intent state machine before parsing.
- If a pending_intent is set on the session, the new utterance is treated
  as a confirmation. Affirmation -> execute (e.g. dispatch to handle_done);
  rejection (or any non-affirmative reply) -> clear and proceed normally.
- Otherwise: classify intent. If a non-teaching intent lands above the
  confidence threshold, set pending_intent and reply with a confirmation
  prompt. All other cases fall through to the normal teaching path.

Intent execution is wired for `done` only — other intents currently log
their classification and fall through to teaching. Future patches add
explicit handlers for restart/next/return-to-hoot.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import error_frames, error_label
from apollo.errors import ParserCouldNotExtractError, SessionFrozenError
from apollo.handlers.intent import (
    INTENT_CONFIDENCE_THRESHOLD,
    classify_intent,
    confirmation_prompt_for,
    detect_confirmation,
)
from apollo.hoot_bridge.reference_answer import (
    ASIDE_COUNT_SESSION_METADATA_KEY,
    ASIDE_MESSAGE_INTENT_TAG,
    MAX_ASIDES_PER_SESSION,
    MESSAGE_KIND_REFERENCE_ASIDE,
    ReferenceAsideResult,
    answer_reference_question,
)
from apollo.hoot_bridge.reference_answer import (
    is_enabled as _interaction4_enabled,
)
from apollo.knowledge_graph.store import KGStore
from apollo.ontology import KGGraph
from apollo.overseer.problem_selector import list_problems_for_concept
from apollo.overseer.topic_score import _GRADED_NODE_TYPES
from apollo.parser.graph_context import build_graph_context
from apollo.parser.parser_llm import parse_utterance
from apollo.persistence.models import (
    ProblemAttempt,
    SessionPhase,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.neo4j_client import KG_DEGRADED_ERRORS, Neo4jClient
from apollo.schemas.problem import Problem
from apollo.smart_questions import plan_next_question
from apollo.stages.model import TEACH_APOLLO
from apollo.subjects.curriculum_db import load_concept_definition
from config.settings import apollo_stages_tables_ready, interaction_allowed_for_concept
from indexing.text_sanitization import storable_text

_LOG = logging.getLogger(__name__)

# INTERACTION4 "ask Hoot" hint lane (apollo/hoot_bridge/reference_answer.py).
# Persona-side framing lives here, not in the bridge: the bridge returns a
# subject-agnostic Hoot answer, and Apollo never claims it as its own
# knowledge (brief: the aside is "visually and structurally outside the
# persona").
_REFERENCE_QUESTION_RESUME_LINE = "Okay, so how does that fit into what you were teaching me?"
# When the relevance guard rejects the aside (in_scope=False, the "That's
# outside what's covered…" refusal), asking how it "fits into" the lesson
# makes no sense — redirect back to the teaching thread instead.
_REFERENCE_QUESTION_OUT_OF_SCOPE_RESUME_LINE = (
    "Okay, let's get back on topic then. What's the next thing you wanted to teach me?"
)
_REFERENCE_QUESTION_CAP_REDIRECT = (
    "I think I've looked enough things up for this session — let's keep teaching so I can "
    "really learn it. What were you saying?"
)
_REFERENCE_QUESTION_APOLOGY = (
    "Hmm, I couldn't look that up right now. Let's keep going — what were you saying?"
)
_REFERENCE_QUESTION_EMPTY = "Type your question above first, then click Ask."

# ----------------------------------------------------------------------
# Turn phase notifications (2026-08-23 study-prep B.1 Tier 1).
#
# The streaming route (`handlers/chat_stream`) is a VIEW of a turn, never a
# second writer: it passes an `on_phase` sink so it can tell the student what
# this turn is doing while the 10-17s LLM chain runs. The BLOCKING route passes
# nothing, so every emit below is a no-op and the blocking payload is
# byte-identical to its pre-streaming behavior (pinned by
# tests/test_chat_phase_sink.py's whole-payload comparison).
#
# These are TURN phases, not wire events — the SSE event names, human-readable
# copy, and ordering guarantees all live in `handlers/chat_stream`.
# ----------------------------------------------------------------------

# Student message is durable (P0.3); the parse/KG chain starts now.
TURN_PHASE_READING = "reading"
# About to enter the unified question-decision call (the 7.8-12s long pole).
TURN_PHASE_THINKING = "thinking"
# Apollo's student-visible reply text is final; `fields["text"]` carries it.
TURN_PHASE_REPLY = "reply"
# The questioning engine self-declared done; auto-`handle_done` starts now.
TURN_PHASE_GRADING = "grading"

# ``(phase, fields) -> None``. Called from `handle_chat`'s own coroutine, never
# from a worker thread, so a sink may assume the running event loop.
PhaseSink = Callable[[str, dict[str, Any]], None]


def _emit(on_phase: PhaseSink | None, phase: str, **fields: Any) -> None:
    """Best-effort turn-phase notification. NEVER raises.

    A progress channel must not be able to fail a teaching turn: a broken sink
    (client gone, queue misuse, serialization bug) is logged and swallowed, so
    the streaming turn degrades to "no visible progress" rather than losing the
    student's work. With `on_phase=None` (the blocking route) this is a single
    identity check.
    """
    if on_phase is None:
        return
    try:
        on_phase(phase, fields)
    except Exception:  # noqa: BLE001 - a view must never break the turn
        _LOG.warning("apollo_turn_phase_emit_failed phase=%s", phase, exc_info=True)


async def _find_problem(
    db: AsyncSession, concept_id: int, problem_id: int, *, course_id: int
) -> Problem:
    """Locate a problem in the DB bank by concept_id + target surrogate id. Mirrors
    done.py's helper. Kept inline rather than hoisted into problem_selector to
    keep that module's contract (problem listing) narrow."""
    for p in await list_problems_for_concept(db, concept_id=concept_id, search_space_id=course_id):
        if p.database_id == problem_id:
            return p
    raise RuntimeError(f"problem {problem_id!r} not in bank for cluster {concept_id!r}")


def _graded_topic_counts(problem: Any, covered_topics: Any) -> tuple[int, int]:
    """``(graded_topic_total, open_graded_topics)`` for the pre-Done coverage
    meter (2026-08-07 bimodal-fix P2.2).

    The student had no way to see how much of the problem was still unaddressed
    before clicking Done. ``graded_topic_total`` counts only reference steps of a
    GRADED type (`_GRADED_NODE_TYPES`) — `definition` / `variable_mapping` nodes
    never enter the grade, so counting them would show a denominator unrelated to
    the score. ``open_graded_topics`` subtracts the graded nodes the live tally
    has marked ``understood`` (the same snapshot that drives `covered_topics`),
    so a celebrated ungraded topic can never make the meter read "done".

    Derived from data this turn already holds — no extra query, no extra LLM
    call. Display-only: any failure to derive either side logs and degrades to
    ``(0, 0)`` rather than breaking a teaching turn — the covered-topics walk is
    inside the guard too, so a `QuestionDecision` shape change (rolling deploy,
    test double, controller regression) can never 500 an ordinary turn for the
    sake of a meter."""
    try:
        graded_ids = {
            str(step.id)
            for step in problem.reference_solution
            if step.entry_type in _GRADED_NODE_TYPES
        }
        understood_ids = {topic.node_id for topic in covered_topics}
    except Exception:
        _LOG.warning(
            "apollo_graded_topic_counts_failed problem=%r",
            getattr(problem, "id", None),
            exc_info=True,
        )
        return 0, 0
    return len(graded_ids), len(graded_ids - understood_ids)


async def _next_turn_index(db: AsyncSession, session_id: int) -> int:
    result = await db.execute(
        select(TutoringMessage.turn_index)
        .where(TutoringMessage.session_id == session_id)
        .order_by(TutoringMessage.turn_index.desc())
        .limit(1)
    )
    latest = result.scalar_one_or_none()
    return (latest + 1) if latest is not None else 0


async def _require_unclaimed(db: AsyncSession, *, session_id: int) -> None:
    """Refuse a teaching turn while a Done owns the grading claim (M4, P3.4).

    A FRESH read every time. `handle_chat` loads `sess` once and the session
    factory sets `expire_on_commit=False`, so the in-memory `sess.phase` is a
    snapshot up to 17s stale by the back half of a turn — useless for this.

    Deliberately NARROWER than `KGStore._ensure_unfrozen`'s
    {PROBLEM_REVEAL, SOLVING, REPORT} triple: M1 removed the transient
    PROBLEM_REVEAL write entirely, and REPORT is the post-grade resting phase in
    which the student can legitimately still be typing, so only the SOLVING
    CLAIM blocks a turn. Raises `SessionFrozenError` → 409 `session_frozen`,
    which the FE already handles.
    """
    phase = (
        await db.execute(select(TutoringSession.phase).where(TutoringSession.id == session_id))
    ).scalar_one_or_none()
    if phase == SessionPhase.SOLVING.value:
        raise SessionFrozenError(session_id=str(session_id))


async def _load_history(
    db: AsyncSession,
    session_id: int,
    attempt_id: int,
) -> list[dict[str, str]]:
    result = await db.execute(
        select(TutoringMessage)
        .where(TutoringMessage.session_id == session_id)
        .where(TutoringMessage.attempt_id == attempt_id)
        .order_by(TutoringMessage.turn_index)
    )
    rows = result.scalars().all()
    out = []
    for row in rows:
        role = "user" if row.role == "student" else "assistant"
        out.append({"role": role, "content": row.content})
    return out


async def _persist_turn(
    db: AsyncSession,
    *,
    session_id: int,
    course_id: int,
    attempt_id: int,
    student_msg: str,
    apollo_msg: str,
) -> None:
    """Append the (student, apollo) turn pair atomically.

    Used by the SHORT lanes only (intent confirmations, aside cap/apology) —
    the normal teaching path persists the student message up front instead
    (`_persist_student_message`, bimodal-fix P0.3) because its LLM chain runs
    10-17s and a Done clicked mid-turn would grade a transcript missing the
    student's last message."""
    next_idx = await _next_turn_index(db, session_id)
    db.add(
        TutoringMessage(
            session_id=session_id,
            course_id=course_id,
            attempt_id=attempt_id,
            role="student",
            content=student_msg,
            turn_index=next_idx,
        )
    )
    db.add(
        TutoringMessage(
            session_id=session_id,
            course_id=course_id,
            attempt_id=attempt_id,
            role="apollo",
            content=apollo_msg,
            turn_index=next_idx + 1,
        )
    )
    await db.commit()


async def _persist_student_message(
    db: AsyncSession,
    *,
    session_id: int,
    course_id: int,
    attempt_id: int,
    content: str,
) -> int:
    """Persist the student's message in its own commit; returns its turn index.

    Done-race fix (2026-08-07 bimodal-fix P0.3, defect I3): the teaching path
    used to persist the (student, apollo) pair only at the END of the turn,
    after 10-17s of LLM work — a Done clicked mid-turn graded a transcript
    missing the student's last (usually best) message. Persisting the student
    row BEFORE the parse/questioning chain closes that window. If the turn
    later fails, the dangling student row is kept deliberately: the transcript
    retains the student's words (grading-favorable), and the next turn's
    history simply includes them."""
    next_idx = await _next_turn_index(db, session_id)
    db.add(
        TutoringMessage(
            session_id=session_id,
            course_id=course_id,
            attempt_id=attempt_id,
            role="student",
            content=content,
            turn_index=next_idx,
        )
    )
    await db.commit()
    return next_idx


async def _persist_apollo_reply(
    db: AsyncSession,
    *,
    session_id: int,
    course_id: int,
    attempt_id: int,
    apollo_msg: str,
) -> None:
    """Append Apollo's reply for a teaching turn whose student message was
    already persisted up front by `_persist_student_message` (P0.3)."""
    next_idx = await _next_turn_index(db, session_id)
    db.add(
        TutoringMessage(
            session_id=session_id,
            course_id=course_id,
            attempt_id=attempt_id,
            role="apollo",
            content=apollo_msg,
            turn_index=next_idx,
        )
    )
    await db.commit()


async def _read_graph_or_empty(store: KGStore, *, attempt_id: int, stage: str):
    """Degraded-mode KG read: `store.read_graph` failing with a
    `KG_DEGRADED_ERRORS` member (Neo4j missing / unreachable / broken
    connection) degrades to an empty `KGGraph` instead of 500ing the chat
    turn — the conversational reply (Postgres + OpenAI) always proceeds.
    """
    try:
        return await store.read_graph(attempt_id=attempt_id)
    except KG_DEGRADED_ERRORS as exc:
        _LOG.warning(
            "apollo_neo4j_degraded stage=%s attempt_id=%s error=%s",
            stage,
            attempt_id,
            exc,
        )
        return KGGraph()


async def _write_kg_or_skip(
    store: KGStore,
    *,
    attempt_id: int,
    nodes: list,
    edges: list,
    source: str,
) -> int:
    """Degraded-mode KG write: `write_nodes`/`write_edges` failing with a
    `KG_DEGRADED_ERRORS` member skips the write entirely (`nodes_added=0`)
    rather than 500ing the turn. Edges are only attempted when nodes wrote
    successfully (mirrors the healthy-path ordering: edges need their
    endpoints to exist)."""
    try:
        nodes_added = await store.write_nodes(
            attempt_id=attempt_id,
            nodes=nodes,
            source=source,
        )
    except KG_DEGRADED_ERRORS as exc:
        _LOG.warning(
            "apollo_neo4j_degraded stage=write_nodes attempt_id=%s error=%s",
            attempt_id,
            exc,
        )
        return 0
    try:
        await store.write_edges(attempt_id=attempt_id, edges=edges, source=source)
    except KG_DEGRADED_ERRORS as exc:
        _LOG.warning(
            "apollo_neo4j_degraded stage=write_edges attempt_id=%s error=%s",
            attempt_id,
            exc,
        )
    return nodes_added


async def _handle_pending_done(
    *,
    db: AsyncSession,
    neo: Neo4jClient | None,
    sess: TutoringSession,
    attempt_id: int,
    message: str,
    store: KGStore,
) -> dict[str, Any] | None:
    """Resolve a pending `done` intent. Returns a chat-shaped response with
    embedded done payload when the student affirms, None when the gate
    should fall through to the normal teaching path (rejection or
    ambiguous reply).
    """
    confirmation = detect_confirmation(message)
    # Either way, the pending state is consumed this turn.
    sess.pending_intent = None

    if not confirmation.affirmed:
        # Treat rejection or ambiguity as "keep teaching". Just clear the
        # pending state and continue — the teaching path takes over.
        await db.commit()
        return None

    # Affirmed -> dispatch handle_done. Imported lazily to avoid the
    # otherwise circular import (handle_done <- store <- chat).
    from apollo.handlers.done import handle_done

    done_result = await handle_done(db=db, neo=neo, session_id=sess.id)

    apollo_reply = "Okay — grading what you've taught me now."
    await _persist_turn(
        db,
        session_id=sess.id,
        course_id=sess.course_id,
        attempt_id=attempt_id,
        student_msg=message,
        apollo_msg=apollo_reply,
    )

    graph = await _read_graph_or_empty(
        store,
        attempt_id=attempt_id,
        stage="handle_pending_done",
    )
    if apollo_stages_tables_ready():
        from apollo.stages.number_note import with_number_note  # noqa: PLC0415

        done_result = await with_number_note(
            db,
            done_result,
            stage=TEACH_APOLLO,
            attempt_id=attempt_id,
            problem_id=sess.current_problem_id,
        )
    return {
        "apollo_reply": apollo_reply,
        "kg_entries_added": 0,
        "kg": graph.model_dump(mode="json"),
        "intent_executed": {"intent": "done", "result": done_result},
    }


async def _execute_reference_question(
    *,
    db: AsyncSession,
    sess: TutoringSession,
    attempt_id: int,
    message: str,
    store: KGStore,
    problem: Problem,
) -> dict[str, Any]:
    """Direct-execute a `reference_question` intent: route the utterance
    through Hoot's QA bridge and return it as an aside, or a plain
    persona reply on cap / failure. Never confirmation-gated (unlike
    `done`) and never raises — a failure in the composed path apologizes
    and falls through as an ordinary teaching-shaped turn, never a 5xx.
    """
    current_count = int((sess.metadata_ or {}).get(ASIDE_COUNT_SESSION_METADATA_KEY, 0))
    if not message.strip():
        _LOG.info(
            "apollo_reference_question_empty session_id=%s attempt_id=%s",
            sess.id,
            attempt_id,
        )
        return await _persist_reference_aside_turn(
            db=db,
            sess=sess,
            attempt_id=attempt_id,
            message=message,
            store=store,
            result=ReferenceAsideResult(
                in_scope=True,
                text=_REFERENCE_QUESTION_EMPTY,
                citations=[],
            ),
            aside_count=current_count,
            graph_stage="reference_question_empty",
        )

    if current_count >= MAX_ASIDES_PER_SESSION:
        await _persist_turn(
            db,
            session_id=sess.id,
            course_id=sess.course_id,
            attempt_id=attempt_id,
            student_msg=message,
            apollo_msg=_REFERENCE_QUESTION_CAP_REDIRECT,
        )
        graph = await _read_graph_or_empty(
            store, attempt_id=attempt_id, stage="reference_question_capped"
        )
        return {
            "apollo_reply": _REFERENCE_QUESTION_CAP_REDIRECT,
            "kg_entries_added": 0,
            "kg": graph.model_dump(mode="json"),
        }

    # Read now: the rollback below expires ``sess``, and an async session
    # cannot reload it on attribute access.
    session_id, course_id = int(sess.id), int(sess.course_id)
    try:
        result = await answer_reference_question(
            db=db,
            course_id=course_id,
            question=message,
            problem=problem,
        )
    except Exception as exc:  # noqa: BLE001 - never a 5xx on a chat turn
        _LOG.warning(
            "apollo_reference_question_failed session_id=%s attempt_id=%s error=%s kind=%s at=%s",
            session_id,
            attempt_id,
            *error_label(exc),
            error_frames(exc),
        )
        # The bridge failure may have aborted the session's transaction (e.g.
        # a retrieval SQL error): roll back so the apology persists on a clean
        # transaction, and keep the persist itself best-effort — a dead
        # connection must still produce the apology reply, not a 5xx
        # (2026-08-01 halfvec schema-drift incident escaped here as a 500).
        try:
            await db.rollback()
            await _persist_turn(
                db,
                session_id=session_id,
                course_id=course_id,
                attempt_id=attempt_id,
                student_msg=message,
                apollo_msg=_REFERENCE_QUESTION_APOLOGY,
            )
        except Exception as exc:  # noqa: BLE001 - apology persistence is best-effort
            _LOG.warning(
                "apollo_reference_question_apology_persist_failed "
                "session_id=%s attempt_id=%s error=%s kind=%s at=%s",
                session_id,
                attempt_id,
                *error_label(exc),
                error_frames(exc),
            )
        graph = await _read_graph_or_empty(
            store, attempt_id=attempt_id, stage="reference_question_failed"
        )
        return {
            "apollo_reply": _REFERENCE_QUESTION_APOLOGY,
            "kg_entries_added": 0,
            "kg": graph.model_dump(mode="json"),
        }

    next_count = current_count + 1
    sess.metadata_ = {**(sess.metadata_ or {}), ASIDE_COUNT_SESSION_METADATA_KEY: next_count}

    return await _persist_reference_aside_turn(
        db=db,
        sess=sess,
        attempt_id=attempt_id,
        message=message,
        store=store,
        result=result,
        aside_count=next_count,
        graph_stage="reference_question",
    )


async def _persist_reference_aside_turn(
    *,
    db: AsyncSession,
    sess: TutoringSession,
    attempt_id: int,
    message: str,
    store: KGStore,
    result: ReferenceAsideResult,
    aside_count: int,
    graph_stage: str,
) -> dict[str, Any]:
    """Persist and return the shared response envelope for an aside turn."""

    resume_line = (
        _REFERENCE_QUESTION_RESUME_LINE
        if result.in_scope
        else _REFERENCE_QUESTION_OUT_OF_SCOPE_RESUME_LINE
    )
    next_idx = await _next_turn_index(db, sess.id)
    db.add(
        TutoringMessage(
            session_id=sess.id,
            course_id=sess.course_id,
            attempt_id=attempt_id,
            role="student",
            content=message,
            turn_index=next_idx,
        )
    )
    db.add(
        TutoringMessage(
            session_id=sess.id,
            course_id=sess.course_id,
            attempt_id=attempt_id,
            role="apollo",
            content=result.text,
            turn_index=next_idx + 1,
            intent=ASIDE_MESSAGE_INTENT_TAG,
            # The structured payload rides with the row so the session
            # snapshot can replay the aside card WITH its citations after a
            # reload (text is `content`, so only citations/in_scope persist).
            message_metadata={
                "aside": {
                    "citations": result.citations,
                    "in_scope": result.in_scope,
                }
            },
        )
    )
    db.add(
        TutoringMessage(
            session_id=sess.id,
            course_id=sess.course_id,
            attempt_id=attempt_id,
            role="apollo",
            content=resume_line,
            turn_index=next_idx + 2,
        )
    )
    await db.commit()

    graph = await _read_graph_or_empty(store, attempt_id=attempt_id, stage=graph_stage)
    return {
        "apollo_reply": resume_line,
        "kg_entries_added": 0,
        "kg": graph.model_dump(mode="json"),
        "message_kind": MESSAGE_KIND_REFERENCE_ASIDE,
        "aside": {
            "text": result.text,
            "citations": result.citations,
            "in_scope": result.in_scope,
        },
        "intent_executed": {"intent": "reference_question", "aside_count": aside_count},
    }


async def _maybe_execute_reference_aside(
    *,
    db: AsyncSession,
    sess: TutoringSession,
    attempt_id: int,
    message: str,
    store: KGStore,
    problem: Problem,
    ask_hoot: bool,
) -> dict[str, Any] | None:
    """Execute the hint lane only for an explicit Ask Hoot request.

    Requests rejected by either rollout gate fall through to the ordinary
    teaching turn. The utterance is still classified for the other existing
    intents, but normal typed turns can never enter the aside executor.
    """
    if not ask_hoot:
        return None
    if not (_interaction4_enabled() and interaction_allowed_for_concept(problem.concept_id)):
        return None
    return await _execute_reference_question(
        db=db,
        sess=sess,
        attempt_id=attempt_id,
        message=message,
        store=store,
        problem=problem,
    )


async def _maybe_intent_confirmation(
    *,
    db: AsyncSession,
    sess: TutoringSession,
    attempt_id: int,
    message: str,
    history: list[dict[str, str]],
    concept,
    store: KGStore,
) -> dict[str, Any] | None:
    """If the new utterance classifies as a non-teaching intent above the
    confidence threshold, persist a confirmation turn and return a
    chat-shaped response. Otherwise return None and let the caller fall
    through to teaching."""
    verdict = await asyncio.to_thread(
        classify_intent,
        utterance=message,
        history=history,
        concept=concept,
    )
    if verdict.intent == "teaching":
        return None
    if verdict.intent == "off_topic":
        _LOG.info(
            "apollo_intent_off_topic_fallthrough intent=%s confidence=%.3f",
            verdict.intent,
            verdict.confidence,
        )
        return None
    if verdict.confidence < INTENT_CONFIDENCE_THRESHOLD:
        return None

    prompt = confirmation_prompt_for(verdict.intent)
    if not prompt:
        return None

    sess.pending_intent = verdict.intent
    await db.commit()

    await _persist_turn(
        db,
        session_id=sess.id,
        course_id=sess.course_id,
        attempt_id=attempt_id,
        student_msg=message,
        apollo_msg=prompt,
    )
    graph = await _read_graph_or_empty(
        store,
        attempt_id=attempt_id,
        stage="maybe_intent_confirmation",
    )
    return {
        "apollo_reply": prompt,
        "kg_entries_added": 0,
        "kg": graph.model_dump(mode="json"),
        "intent_pending": {
            "intent": verdict.intent,
            "confidence": verdict.confidence,
        },
    }


async def handle_chat(
    *,
    db: AsyncSession,
    neo: Neo4jClient | None,
    session_id: int,
    message: str,
    ask_hoot: bool = False,
    on_phase: PhaseSink | None = None,
) -> dict[str, Any]:
    # Cleaned before anything reads it: the model calls cannot send an unpaired
    # surrogate either, and every lane below stores the message.
    message = storable_text(message)
    store = KGStore(db, neo)

    sess = (
        await db.execute(select(TutoringSession).where(TutoringSession.id == session_id))
    ).scalar_one()
    current_attempt = (
        (
            await db.execute(
                select(ProblemAttempt)
                .where(ProblemAttempt.session_id == session_id)
                .where(ProblemAttempt.problem_id == sess.current_problem_id)
                .order_by(ProblemAttempt.id.desc())
            )
        )
        .scalars()
        .first()
    )
    if current_attempt is None:
        raise RuntimeError(f"no current ProblemAttempt for session {session_id}")

    # M4 (P3.4) — check #1, before ANY LLM spend (concept load, aside lane,
    # intent classification). A turn that starts inside the grading window is
    # refused outright instead of being half-written into a transcript that is
    # already being graded.
    await _require_unclaimed(db, session_id=session_id)

    concept = await load_concept_definition(
        db, concept_id=sess.concept_id, search_space_id=sess.course_id
    )
    # Resolved up front so an explicit Ask Hoot request can use it for the
    # leakage-exclusion lookup before the normal teaching path.
    problem = await _find_problem(
        db, sess.concept_id, sess.current_problem_id, course_id=sess.course_id
    )

    aside_response = await _maybe_execute_reference_aside(
        db=db,
        sess=sess,
        attempt_id=current_attempt.id,
        message=message,
        store=store,
        problem=problem,
        ask_hoot=ask_hoot,
    )
    if aside_response is not None:
        return aside_response

    # ---- Intent state machine (item #5) -------------------------------
    # Step 1: if a pending intent exists, see if this turn confirms it.
    if sess.pending_intent == "done":
        result = await _handle_pending_done(
            db=db,
            neo=neo,
            sess=sess,
            attempt_id=current_attempt.id,
            message=message,
            store=store,
        )
        if result is not None:
            return result
        # Fell through (rejection / ambiguous) -> continue to teaching.
    elif sess.pending_intent is not None:
        # Other pending intents are just cleared; full handlers come later.
        sess.pending_intent = None
        await db.commit()

    # Step 2: classify new utterance. Above-threshold non-teaching ->
    # confirmation prompt + pending_intent set.
    history_pre = await _load_history(db, session_id, int(current_attempt.id))
    intent_response = await _maybe_intent_confirmation(
        db=db,
        sess=sess,
        attempt_id=current_attempt.id,
        message=message,
        history=history_pre,
        concept=concept,
        store=store,
    )
    if intent_response is not None:
        return intent_response

    # ---- Normal teaching path -----------------------------------------
    # Done-race fix (P0.3): persist the student message NOW, before the long
    # parse + questioning LLM chain (10-17s), so a Done clicked mid-turn
    # grades a transcript that already contains it. `history_pre` was loaded
    # above, so the transcript handed to the question planner below does not
    # double-count this message. Apollo's reply is appended at the end of the
    # turn by `_persist_apollo_reply`.
    # M4 — check #2. The intent classifier runs ~1-2s in a thread; a Done can
    # claim the session inside that window (the documented P0.3 residual). Re-read
    # before the message becomes durable.
    await _require_unclaimed(db, session_id=session_id)
    student_turn_index = await _persist_student_message(
        db,
        session_id=session_id,
        course_id=sess.course_id,
        attempt_id=int(current_attempt.id),
        content=message,
    )
    _emit(on_phase, TURN_PHASE_READING)

    # Cross-turn linking (WU-2B): read the CURRENT subgraph (everything taught
    # so far this attempt — the new turn's nodes aren't written until after
    # parsing) and project it into a GraphContext the parser threads in so it
    # can emit edges referencing prior-turn node ids.
    prior_graph = await _read_graph_or_empty(
        store,
        attempt_id=current_attempt.id,
        stage="prior_graph",
    )
    graph_context = build_graph_context(prior_graph)
    try:
        nodes, edges = await asyncio.to_thread(
            parse_utterance,
            message,
            concept=concept,
            attempt_id=current_attempt.id,
            graph_context=graph_context,
        )
    except ParserCouldNotExtractError:
        # The student only ever converses with Apollo: a turn the parser
        # cannot structure contributes zero KG entries and falls through to
        # the conversational reply instead of surfacing a 422 error card.
        nodes, edges = [], []
        _LOG.info(
            "apollo_parser_no_extract_fallthrough attempt_id=%s message_len=%d",
            current_attempt.id,
            len(message),
        )
    # write_nodes de-dups cross-turn re-assertions by id (WU-2B): a node whose
    # id already exists is reused, not re-minted, so the returned count is the
    # genuinely-new entries only. Degraded Neo4j -> writes are skipped
    # entirely and nodes_added=0 (see `_write_kg_or_skip`); the conversational
    # reply below always proceeds regardless.
    nodes_added = await _write_kg_or_skip(
        store,
        attempt_id=current_attempt.id,
        nodes=nodes,
        edges=edges,
        source="parser",
    )

    student_graph = await _read_graph_or_empty(
        store,
        attempt_id=current_attempt.id,
        stage="student_graph",
    )
    # The question ledger's turn bookkeeping keys off the STUDENT message's
    # index — before P0.3 this was computed here (the index the pair-persist
    # would assign); the early persist already fixed that same value.
    next_idx = student_turn_index

    # One-call reference-driven question controller. The same model assesses
    # the full student transcript and writes Apollo's answer-safe next reply.
    # The opportunity ledger still caps each reference node at one question;
    # when no eligible target remains, grade automatically.
    full_transcript = [
        ("student" if item["role"] == "user" else "apollo", item["content"]) for item in history_pre
    ] + [("student", message)]
    # M4 — check #3, before the question-planner call (and therefore before its
    # ledger write, modulo the planner's own LLM latency — a residual sub-window,
    # see chat.md). The parse + KG chain runs 10-17s;
    # a tally row committed after `done._question_ledger`'s single unlocked
    # SELECT is silently orphaned, and `times_asked` written into a grading
    # window mis-scopes the P1.2b denominator. The student row persisted above is
    # deliberately KEPT (the documented dangling-row rule) — it is inside the
    # transcript the winner grades.
    await _require_unclaimed(db, session_id=session_id)
    _emit(on_phase, TURN_PHASE_THINKING)
    decision = await plan_next_question(
        db,
        course_id=int(sess.course_id),
        attempt_id=int(current_attempt.id),
        session_id=session_id,
        problem=problem,
        transcript=full_transcript,
        turn_index=next_idx,
    )
    covered_topics = [
        {"node_id": topic.node_id, "display_name": topic.display_name}
        for topic in decision.covered_topics
    ]
    graded_topic_total, open_graded_topics = _graded_topic_counts(problem, decision.covered_topics)
    if decision.action == "ask":
        validated = decision.question or "Can you explain that part one more time?"
    else:
        validated = "Thanks — I have enough to grade what you taught me."
    await _persist_apollo_reply(
        db,
        session_id=session_id,
        course_id=sess.course_id,
        attempt_id=int(current_attempt.id),
        apollo_msg=validated,
    )
    # The frame goes out only once the row is DURABLE (review wave). Emitting
    # first put the reply on the wire ahead of the commit, so a commit failure
    # left the student reading a reply that no refresh could ever show again.
    # It still runs before the auto-done branch below, so the reply is never
    # held hostage to the 6-14s grading run — the cost of the correct order is
    # one local INSERT + commit. `ApolloChat`'s keep-rule comment in the student
    # UI cites exactly this ordering; that citation is now true by construction.
    _emit(on_phase, TURN_PHASE_REPLY, text=validated)
    if decision.action == "done":
        from apollo.errors import GradingInProgressError  # noqa: PLC0415
        from apollo.handlers.done import handle_done  # noqa: PLC0415

        # This Done was decided by the questioning engine (budget exhaustion /
        # coverage-sufficient), not clicked by the student — stamp it for
        # grade forensics (bimodal-fix P0.4).
        #
        # M1 (P3.4): the student may have clicked Done a moment earlier, in
        # which case that request owns the grading claim and this one loses it.
        # An auto-done is not a student action, so it must NEVER surface an
        # error: skip the dispatch, log it, and serve the ordinary teaching
        # reply. The winner's grade reaches the student through its own
        # response; re-raising here would 409 a turn the student did not
        # initiate.
        _emit(on_phase, TURN_PHASE_GRADING)
        try:
            done_result = await handle_done(db=db, neo=neo, session_id=session_id, auto_done=True)
        except GradingInProgressError:
            _LOG.info(
                "apollo_auto_done_claim_lost session_id=%s attempt_id=%s",
                session_id,
                int(current_attempt.id),
            )
            done_result = None
        if done_result is not None and apollo_stages_tables_ready():
            from apollo.stages.number_note import with_number_note  # noqa: PLC0415

            done_result = await with_number_note(
                db,
                done_result,
                stage=TEACH_APOLLO,
                attempt_id=int(current_attempt.id),
                problem_id=sess.current_problem_id,
            )
        payload = {
            "apollo_reply": validated,
            "kg_entries_added": nodes_added,
            "kg": student_graph.model_dump(mode="json"),
            "covered_topics": covered_topics,
            "graded_topic_total": graded_topic_total,
            "open_graded_topics": open_graded_topics,
        }
        if done_result is not None:
            payload["intent_executed"] = {"intent": "done", "result": done_result}
        return payload
    return {
        "apollo_reply": validated,
        "kg_entries_added": nodes_added,
        "kg": student_graph.model_dump(mode="json"),
        "covered_topics": covered_topics,
        "graded_topic_total": graded_topic_total,
        "open_graded_topics": open_graded_topics,
        "question_target": decision.target_node_id,
    }
