"""One practice turn: accept, read, decide, write, finish (contracts 6.4).

The order of the recipe lives here and nothing else: the writes are
``turn_store``'s, the transition is ``engine``'s, the words are ``tutor``'s.
Progress is reported only through ``emit``, so this module needs no transport.
"""

from __future__ import annotations

import asyncio
import dataclasses
import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem, ProblemAttempt, TutoringMessage
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import guards, practice, topup_hook
from apollo.stages.errors import (
    EmptyMessageError,
    MessageTooLongError,
    StageNotAvailableError,
    StepScriptChangedError,
    StepScriptUnavailableError,
)
from apollo.stages.guards import StageContext
from apollo.stages.model import COACHED
from apollo.stages.practice import citations, engine, finish, turn_store, tutor
from apollo.stages.practice.state import PracticeState, load_state, new_state
from apollo.stages.practice.view import practice_view
from apollo.stages.script_schema import ProblemFacts, StoredScript
from apollo.stages.scripts import load_usable_script
from config.settings import apollo_stages_enabled_for_course
from indexing.text_sanitization import strip_nul

_LOG = logging.getLogger(__name__)

MAX_MESSAGE_CHARS = 8_000
TURN_DEADLINE_S = 45.0
_WORKING = {
    "checking": "Hoot is checking your answer…",
    "sources": "Hoot is looking through your course material…",
    "writing": "Hoot is writing a reply…",
    "verifying": "Hoot is reading the reply over…",
}

#: ``emit(event, data)``: the frames of contracts 6.4, without ``error``.
Emit = Callable[[str, dict[str, Any]], None]


@dataclass(frozen=True)
class _Script:
    """What a turn reads of the problem, as plain data: a rollback expires rows."""

    stored: StoredScript
    sha: str
    problem: ProblemFacts


async def run_turn(
    db: AsyncSession,
    *,
    context: StageContext,
    action: engine.Action,
    message: str | None,
    rev: int,
    emit: Emit,
) -> dict[str, Any]:
    """Run one turn and return the response body. The caller has run the route's guards."""
    deadline = time.monotonic() + TURN_DEADLINE_S
    if action == "answer":
        message = _checked_message(message)
    assert context.attempt_id is not None  # a stage session has a current attempt
    attempt = await _attempt(db, context.attempt_id)
    if context.stage not in practice.SERVED_STAGES:
        guards.refuse(StageNotAvailableError(), session_id=attempt.session_id, stage=context.stage)
    if action == "open" and attempt.opened_at is not None:
        return await _stored_opening(db, context.attempt_id, attempt.session_id, emit)

    # A finished attempt takes no turn, so it needs no script: accept_turn refuses it.
    script = None
    if attempt.practice_completed_at is None:
        script = await _load_script(db, context, attempt)
    await db.rollback()
    accepted = await turn_store.accept_turn(
        db, context=context, action=action, message=message, client_rev=rev
    )
    assert script is not None
    try:
        emit("received", {"session_id": accepted.session_id})
        transition, reply, finished = await _play(
            db,
            context=context,
            accepted=accepted,
            script=script,
            action="answer" if action == "retry" else action,
            deadline=deadline,
            emit=emit,
        )
    except BaseException:
        await asyncio.shield(
            turn_store.release_turn(db, attempt_id=context.attempt_id, token=accepted.token)
        )
        raise
    return await _respond(db, context, accepted, transition, reply, finished, emit)


def _checked_message(message: str | None) -> str:
    """The message without what Postgres cannot store. An insert that failed on one
    would put the student's text in the server log."""
    storable = strip_nul(message or "").encode("utf-8", "ignore").decode("utf-8")
    if not storable.strip():
        raise EmptyMessageError()
    if len(storable) > MAX_MESSAGE_CHARS:
        raise MessageTooLongError()
    return storable


async def _attempt(db: AsyncSession, attempt_id: int) -> Any:
    result: Result[Any] = await db.execute(
        select(
            ProblemAttempt.session_id,
            StageAttempt.opened_at,
            StageAttempt.practice_completed_at,
            StageAttempt.practice_state,
        )
        .join(StageAttempt, StageAttempt.attempt_id == ProblemAttempt.id)
        .where(ProblemAttempt.id == attempt_id)
    )
    return result.one()


async def _load_script(db: AsyncSession, context: StageContext, attempt: Any) -> _Script:
    """The script to start on, or the one an opened attempt started with."""
    problem = await db.get_one(Problem, context.problem_id)
    row = await load_usable_script(db, problem)
    stored = None
    if row is not None:
        try:
            stored = StoredScript.model_validate(row.script)
        except ValidationError:
            _LOG.error("apollo_practice_script_invalid problem_id=%s", problem.id, exc_info=True)
    if row is None or stored is None:
        guards.refuse(
            StepScriptUnavailableError(), session_id=attempt.session_id, stage=context.stage
        )
    state = load_state(attempt.practice_state)
    pinned = state.script_sha if state else None
    if attempt.opened_at is not None and pinned != row.script_sha:
        guards.refuse(StepScriptChangedError(), session_id=attempt.session_id, stage=context.stage)
    return _Script(stored, str(row.script_sha), ProblemFacts.from_row(problem))


async def _play(
    db: AsyncSession,
    *,
    context: StageContext,
    accepted: turn_store.AcceptedTurn,
    script: _Script,
    action: engine.Action,
    deadline: float,
    emit: Emit,
) -> tuple[engine.Transition, tutor.TutorReply, turn_store.FinishedTurn]:
    """Steps B and C of the recipe. No transaction is open at either model call."""
    state = accepted.state or new_state(script.stored, script.sha)
    student = accepted.student_message
    # What a 503 echoes (contracts 6.4): the stored row, without its text.
    kept = {key: student[key] for key in ("id", "turn_index")} if student else None
    assert context.attempt_id is not None
    history, attempt_text = await _history(db, context.attempt_id, state, accepted.stage, student)
    turn = tutor.TurnContext(
        script=script.stored,
        problem=script.problem,
        student_message=student["content"] if student else "",
        history=history,
        attempt_text=attempt_text,
    )
    await db.rollback()

    readings = judged = None
    usage: tuple[Any, ...] = ()
    if action == "answer":
        _working(emit, "checking")
        readings = engine.read_message(state, script.stored, turn.student_message)
        if engine.needs_judge(state, script.stored, accepted.stage, readings):
            judged, usage = await tutor.judge_message(
                turn, state, accepted.stage, readings, deadline=deadline, student_row=kept
            )
    transition = engine.decide(state, script.stored, accepted.stage, action, readings, judged)
    for made in transition.cells:  # for the pilot: no student text and no saved value
        assert student is not None
        _LOG.info(
            "apollo_practice_numeric message_id=%s check=%s code=%s judge=%s cell=%s",
            student["id"],
            made.check,
            made.code,
            made.said,
            made.cell,
        )

    position = _turn_step(transition)
    if transition.kind != "decline" and position is not None:
        transition, bundle = await _sources(
            db,
            # The claim's context holds the stage from before a drop.
            dataclasses.replace(context, stage=transition.stage),
            script.stored,
            transition,
            position,
            emit,
        )
        turn = dataclasses.replace(turn, sources=bundle)
    await db.rollback()

    _working(emit, "writing")
    written = await tutor.write_reply(
        transition,
        turn,
        deadline=deadline,
        usage=usage,
        student_row=kept,
        on_draft=lambda: _working(emit, "verifying"),
    )
    finished = await turn_store.finish_turn(
        db,
        accepted=accepted,
        context=context,
        state=transition.state,
        stage=transition.stage,
        reply=turn_store.Reply(
            content=written.content,
            step=_stored_step(transition, position),
            action=action,
            citations=written.citations,
            usage=written.usage,
            fallback=written.fallback,
        ),
        completion=script.stored if transition.completes else None,
    )
    return transition, written, finished


def _working(emit: Emit, stage: str) -> None:
    emit("working", {"stage": stage, "message": _WORKING[stage]})


async def _history(
    db: AsyncSession,
    attempt_id: int,
    state: PracticeState,
    stage: int,
    student: Mapping[str, Any] | None,
) -> tuple[list[dict[str, str]], str]:
    """(the messages the calls are sent, without this turn's own, and every
    message the student typed in the attempt).

    With a step in play they are those since Hoot entered it; Coached has none,
    so there they are the last few of the attempt.
    """
    result: Result[Any] = await db.execute(
        select(
            TutoringMessage.id,
            TutoringMessage.role,
            TutoringMessage.content,
            TutoringMessage.message_metadata,
        )
        .where(TutoringMessage.attempt_id == attempt_id)
        .order_by(TutoringMessage.turn_index)
    )
    lines: list[dict[str, str]] = []
    typed: list[str] = []
    entered = stage == COACHED
    for row in result:
        hoot = row.role == "apollo"
        if not hoot:
            typed.append(str(row.content))
        if not entered and hoot:
            assert state.current is not None
            entered = row.message_metadata["tutor"]["step"] == state.current + 1
        if entered and (student is None or row.id != student["id"]):
            lines.append({"role": "hoot" if hoot else "student", "text": str(row.content)})
    if stage == COACHED:  # also on the turn that drops out of it
        lines = lines[-tutor.COACHED_HISTORY :]
    return lines, "\n".join(typed)


def _turn_step(transition: engine.Transition) -> int | None:
    """The step this turn's reply is about, or ``None`` when Coached names none."""
    if transition.stage == COACHED:
        return transition.step if transition.hint_step is None else transition.hint_step
    # The step in play, or the one just closed when none is left.
    current = transition.state.current
    return transition.closed_steps[0] if current is None else current


def _stored_step(transition: engine.Transition, position: int | None) -> int | None:
    """The 1-based step kept on the reply row, which the snapshot sends to the
    browser: in Coached only one that is done or that a hint has named."""
    if position is None:
        return None
    state = transition.state
    named = position in state.done_steps or state.steps[position].hints
    return position + 1 if transition.stage != COACHED or named else None


async def _sources(
    db: AsyncSession,
    context: StageContext,
    script: StoredScript,
    transition: engine.Transition,
    position: int,
    emit: Emit,
) -> tuple[engine.Transition, citations.SourceBundle]:
    """The step's sources, looked up and kept in the state the first time it is
    taught. Coached teaches a step only by hinting at it."""
    state = transition.state
    teaches = transition.stage != COACHED or transition.hint_step is not None
    if teaches and state.steps[position].sources is None:
        _working(emit, "sources")
        found = await citations.find_step_sources(
            db, context=context, script=script, step_index=position, state=state
        )
        steps = list(state.steps)
        steps[position] = steps[position].model_copy(update={"sources": found})
        state = state.model_copy(update={"steps": steps})
    bundle = await citations.reload_step_sources(
        db, context=context, script=script, step_index=position, state=state
    )
    return dataclasses.replace(transition, state=state), bundle


async def _respond(
    db: AsyncSession,
    context: StageContext,
    accepted: turn_store.AcceptedTurn,
    transition: engine.Transition,
    written: tutor.TutorReply,
    finished: turn_store.FinishedTurn,
    emit: Emit,
) -> dict[str, Any]:
    """The turn is committed: nothing here may turn it into an error."""
    reply = {
        "id": finished.reply_id,
        "content": written.content,
        "citations": written.citations,
    }
    emit("reply", {"reply": reply})
    payload: dict[str, Any] = {
        "reply": reply,
        # From what was just stored, so that it needs no read that could fail.
        "practice": practice_view(
            state=transition.state,
            rev=finished.rev,
            stage=transition.stage,
            started_stage=accepted.started_stage,
            opened=True,
            finished=transition.completes,
            pending=None,
            in_flight=False,
        ),
    }
    if finished.recap is not None:
        await _request_topup(context, accepted.user_id)
        payload["recap"] = await _recap(db, context, accepted.user_id, finished)
    emit("complete", {"payload": payload})
    return payload


async def _request_topup(context: StageContext, user_id: str) -> None:
    if not apollo_stages_enabled_for_course(context.course_id):
        return
    assert context.concept_id is not None  # a stage session is started on a concept
    try:
        await topup_hook.request_topup(
            course_id=context.course_id,
            concept_id=context.concept_id,
            difficulty=context.difficulty,
            user_id=user_id,
        )
    except Exception:
        _LOG.exception("apollo_practice_topup_failed attempt_id=%s", context.attempt_id)


async def _recap(
    db: AsyncSession, context: StageContext, user_id: str, finished: turn_store.FinishedTurn
) -> dict[str, Any]:
    assert finished.recap is not None and finished.progress is not None
    try:
        return await finish.serve_recap(
            db,
            finished.recap,
            user_id=user_id,
            course_id=context.course_id,
            concept_id=context.concept_id,
            difficulty=context.difficulty,
            progress=finished.progress,
        )
    except Exception:
        _LOG.exception("apollo_practice_recap_readiness_failed attempt_id=%s", context.attempt_id)
        await db.rollback()
        # The picker, where the recap's button leads, says whether it is ready.
        following = {**finished.recap["next"], "ready": True, "not_ready_reason": None}
        return {**finished.recap, "next": following, "progress": finished.progress}


async def _stored_opening(
    db: AsyncSession, attempt_id: int, session_id: int, emit: Emit
) -> dict[str, Any]:
    """``open`` again: what Hoot opened with, with no claim and no model call."""
    result: Result[Any] = await db.execute(
        select(TutoringMessage.id, TutoringMessage.content, TutoringMessage.message_metadata)
        .where(TutoringMessage.attempt_id == attempt_id, TutoringMessage.role == "apollo")
        .order_by(TutoringMessage.turn_index)
        .limit(1)
    )
    row = result.one()  # stored in the commit that set opened_at
    reply = {
        "id": int(row.id),
        "content": str(row.content),
        "citations": row.message_metadata["tutor"]["citations"],
    }
    payload = {"reply": reply, "practice": await turn_store.current_view(db, attempt_id)}
    emit("received", {"session_id": session_id})
    emit("reply", {"reply": reply})
    emit("complete", {"payload": payload})
    return payload
