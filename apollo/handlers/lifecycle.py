"""Session lifecycle handlers for Slice 0a: /retry, /end, GET /sessions/{id}."""
from __future__ import annotations

import logging
from typing import Any

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.hoot_bridge.reference_answer import (
    ASIDE_MESSAGE_INTENT_TAG,
    MESSAGE_KIND_REFERENCE_ASIDE,
)
from apollo.hoot_bridge.reference_answer import is_enabled as _interaction4_enabled
from apollo.knowledge_graph.store import KGStore
from apollo.persistence.models import (
    Concept,
    Problem,
    ProblemAttempt,
    SessionPhase,
    SessionStatus,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.neo4j_client import KG_DEGRADED_ERRORS, Neo4jClient
from apollo.schemas.problem import Problem as ProblemSchema
from apollo.stages.snapshot import build_stage_snapshot
from config.settings import apollo_stages_tables_ready, interaction_allowed_for_concept

_LOG = logging.getLogger(__name__)


async def handle_retry(*, db: AsyncSession, session_id: int) -> dict[str, Any]:
    """Student clicked retry on the report — start a FRESH attempt at the same problem.

    Fresh-slate semantics (2026-07-13 prod hotfix): when the current attempt is
    already resolved (``result`` non-null — the post-grade retry), create a NEW
    ``ProblemAttempt`` row for the same problem. Every "current attempt" lookup
    is most-recent-by-id, so the transcript/KG start empty and the next Done
    grades (and writes its grading artifact under) the new attempt_id — a second
    Done can no longer collide with ``uq_grading_artifact_attempt_role``. The
    graded attempt stays untouched as history.

    When the current attempt is still in flight (``result`` null), retry stays a
    pure phase flip so a stray /retry can never orphan in-progress teaching.
    """
    # Row lock so a double-clicked /retry can't race into two fresh attempts
    # (same posture as handle_next). SQLite ignores it.
    sess = (
        await db.execute(
            select(TutoringSession).where(TutoringSession.id == session_id).with_for_update()
        )
    ).scalar_one()

    current_attempt = None
    if sess.current_problem_id:
        current_attempt = (
            await db.execute(
                select(ProblemAttempt)
                .where(ProblemAttempt.session_id == session_id)
                .where(ProblemAttempt.problem_id == sess.current_problem_id)
                .order_by(ProblemAttempt.id.desc())
            )
        ).scalars().first()

    new_attempt_id: int | None = None
    if current_attempt is not None and current_attempt.result is not None:
        new_attempt = ProblemAttempt(
            session_id=session_id,
            course_id=sess.course_id,
            user_id=sess.user_id,
            problem_id=current_attempt.problem_id,
            difficulty=current_attempt.difficulty,
        )
        db.add(new_attempt)
        await db.flush()
        new_attempt_id = int(new_attempt.id)

    # These fields are session-scoped caches/state machines. They must not
    # carry an old attempt into a retry that promises a blank slate.
    sess.pending_intent = None
    sess.history_summary = None
    sess.history_summary_up_to_turn = None
    sess.phase = SessionPhase.TEACHING.value
    await db.commit()
    return {"ok": True, "attempt_id": new_attempt_id}


async def handle_end(
    *,
    db: AsyncSession,
    neo: Neo4jClient | None,
    session_id: int,
) -> dict[str, Any]:
    """Student clicked 'End session' — mark the session ended.

    Retention (§7 retention change, WU-3C1): per-attempt Neo4j subgraphs are
    PERSISTED — `handle_end` no longer deletes them. Cross-attempt connectivity
    comes free (two attempts resolving to the same :Canon node are two hops
    apart). A future janitor prunes old subgraphs via
    `KGStore.delete_subgraph`; `restart_problem` is the ONLY explicit student
    wipe. The `neo` param is retained for signature parity with the other
    lifecycle handlers (api.py threads it positionally-by-keyword); it is
    unused here now that no Neo4j write happens at end-of-session.
    """
    sess = (await db.execute(select(TutoringSession).where(TutoringSession.id == session_id))).scalar_one()
    sess.status = SessionStatus.ended.value
    await db.commit()

    return {"ok": True}


async def handle_get_session(
    *,
    db: AsyncSession,
    neo: Neo4jClient | None,
    session_id: int,
) -> dict[str, Any]:
    sess = (await db.execute(select(TutoringSession).where(TutoringSession.id == session_id))).scalar_one()

    current_attempt_id: int | None = None
    if sess.current_problem_id:
        current_attempt_id = (await db.execute(
            select(ProblemAttempt.id)
            .where(ProblemAttempt.session_id == session_id)
            .where(ProblemAttempt.problem_id == sess.current_problem_id)
            .order_by(ProblemAttempt.id.desc())
        )).scalars().first()

    store = KGStore(db, neo)
    if current_attempt_id is not None:
        try:
            graph = await store.read_graph(attempt_id=current_attempt_id)
            kg = graph.model_dump(mode="json")
        except KG_DEGRADED_ERRORS as exc:
            _LOG.warning(
                "apollo_neo4j_degraded stage=get_session attempt_id=%s error=%s",
                current_attempt_id, exc,
            )
            kg = {"nodes": [], "edges": []}
        msgs = (await db.execute(
            select(TutoringMessage)
            .where(TutoringMessage.attempt_id == current_attempt_id)
            .order_by(TutoringMessage.turn_index)
        )).scalars().all()
    else:
        kg = {"nodes": [], "edges": []}
        msgs = []

    problem = None
    problem_concept_slug: str | None = None
    if sess.current_problem_id and sess.concept_id is not None:
        problem_row = (await db.execute(
            select(Problem, Concept.slug)
            .join(Concept, Concept.id == Problem.concept_id)
            .where(
                Problem.id == sess.current_problem_id,
                Problem.course_id == sess.course_id,
                Concept.course_id == sess.course_id,
                Problem.concept_id == sess.concept_id,
                Problem.tier == 2,
                Problem.quarantined_at.is_(None),
            )
        )).one_or_none()
        if problem_row is not None:
            row, concept_slug = problem_row
            try:
                p = ProblemSchema.model_validate(
                    {**row.to_pydantic_payload(concept_slug=concept_slug), "database_id": row.id}
                )
            except ValidationError:
                _LOG.warning(
                    "Apollo session %s current problem %s has an invalid payload",
                    session_id, sess.current_problem_id,
                )
            else:
                problem_concept_slug = p.concept_id
                problem = {
                    "id": p.id,
                    "concept_id": p.concept_id,
                    "difficulty": p.difficulty,
                    "problem_text": p.problem_text,
                    "given_values": p.given_values,
                    "target_unknown": p.target_unknown,
                }

    # Mirrors the chat-handler aside gate (INTERACTION4 + concept allowlist)
    # so the UI only renders the Ask Hoot button where the lane can run;
    # off-allowlist ask_hoot requests would otherwise silently fall through
    # to an ordinary teaching turn.
    ask_hoot_available = bool(
        problem is not None
        and _interaction4_enabled()
        and interaction_allowed_for_concept(problem_concept_slug)
    )

    payload = {
        "session_id": sess.id,
        "user_id": sess.user_id,
        "search_space_id": sess.search_space_id,
        "concept_id": sess.concept_id,
        "status": sess.status,
        "phase": sess.phase,
        "problem": problem,
        "kg": kg,
        "ask_hoot_available": ask_hoot_available,
        "messages": [_snapshot_message(m) for m in msgs],
    }
    if apollo_stages_tables_ready():
        payload.update(
            await build_stage_snapshot(
                db, session=sess, attempt_id=current_attempt_id, messages=msgs
            )
        )
    return payload


def _snapshot_message(m: TutoringMessage) -> dict[str, Any]:
    """Serialize one transcript row for the session snapshot.

    INTERACTION4 aside rows (stored intent ``ASIDE_MESSAGE_INTENT_TAG``) are
    translated to the wire tag ``"reference_aside"`` — the same value the chat
    response uses for ``message_kind`` and the only intent the student UI keys
    on — plus a reconstructed ``aside`` payload from the row's metadata so a
    reloaded transcript keeps its citation chips. Rows persisted before the
    metadata was stored carry the intent but no ``aside`` (the UI renders the
    card without chips, its pre-existing degraded mode). Internal intent tags
    on other rows are deliberately not exposed.
    """
    out: dict[str, Any] = {"role": m.role, "content": m.content, "turn_index": m.turn_index}
    if m.intent == ASIDE_MESSAGE_INTENT_TAG:
        out["intent"] = MESSAGE_KIND_REFERENCE_ASIDE
        aside = (m.message_metadata or {}).get("aside")
        if isinstance(aside, dict):
            out["aside"] = {
                "text": m.content,
                "citations": aside.get("citations") or [],
                "in_scope": bool(aside.get("in_scope", True)),
            }
    return out
