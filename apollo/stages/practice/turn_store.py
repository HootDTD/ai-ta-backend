"""The writes of one practice turn (contracts 6.4 recipe, 6.6).

``accept_turn`` claims the stage row and stores the student's message,
``finish_turn`` stores the new state and Hoot's reply, ``release_turn`` gives
the claim back after a failure. Each is one transaction, and none is open while
a model is called. ``practice_rev`` is the fencing token: every write to a stage
row is guarded by it.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from itertools import count
from typing import Any, NoReturn, TypeVar

from sqlalchemy import Result, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import (
    ProblemAttempt,
    SessionPhase,
    SessionStatus,
    TutoringMessage,
    TutoringSession,
)
from apollo.persistence.progress_repo import apply_xp
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import guards
from apollo.stages.errors import (
    ActionNotAllowedError,
    PracticeFinishedError,
    PracticeTurnConflictError,
    PracticeTurnInProgressError,
    SessionClosedError,
    TurnLimitReachedError,
)
from apollo.stages.guards import StageContext
from apollo.stages.model import implemented_stages
from apollo.stages.practice import engine, finish
from apollo.stages.practice.state import PracticeState, dump_state, load_state
from apollo.stages.practice.view import practice_view
from apollo.stages.script_schema import StoredScript

_LOG = logging.getLogger(__name__)

PRACTICE_TURN_STALE_AFTER = timedelta(seconds=90)
_TRIES = 3
_REFUSALS = {
    "action_not_allowed": ActionNotAllowedError,
    "practice_turn_conflict": PracticeTurnConflictError,
    "turn_limit_reached": TurnLimitReachedError,
}

_Result = TypeVar("_Result")


@dataclass(frozen=True)
class AcceptedTurn:
    token: int  # the ``practice_rev`` this turn holds
    state: PracticeState | None  # ``None`` until the attempt is opened
    stage: int
    started_stage: int
    opened: bool
    # ``{id, turn_index, content}``: the row just stored, or the one ``retry`` re-runs.
    student_message: dict[str, Any] | None
    session_id: int
    user_id: str


@dataclass(frozen=True)
class Reply:
    """Hoot's reply as it is stored."""

    content: str
    step: int | None  # 1-based
    action: str
    citations: list[dict[str, Any]]
    usage: dict[str, Any]
    fallback: bool


@dataclass(frozen=True)
class FinishedTurn:
    reply_id: int
    rev: int
    progress: dict[str, Any] | None  # set, with ``recap``, on the turn that completes
    recap: dict[str, Any] | None  # as stored, without ``progress``


def pending_turn(messages: Sequence[Any]) -> dict[str, Any] | None:
    """``messages`` are one attempt's, in turn order."""
    if not messages or messages[-1].role != "student":
        return None
    return {"message_id": messages[-1].id, "action": "answer"}


def in_flight(row: Any, now: datetime) -> bool:
    claimed: datetime | None = row.turn_claimed_at
    if claimed is None:
        return False
    if claimed.tzinfo is None:  # SQLite returns the stored UTC without its zone
        claimed = claimed.replace(tzinfo=UTC)
    return claimed >= now - PRACTICE_TURN_STALE_AFTER


def view_of(row: Any, messages: Sequence[Any]) -> dict[str, Any]:
    """The ``practice`` object for a stage row and its attempt's messages."""
    return practice_view(
        state=load_state(row.practice_state),
        rev=row.practice_rev,
        stage=row.stage,
        started_stage=row.started_stage,
        opened=row.opened_at is not None,
        finished=row.practice_completed_at is not None,
        pending=pending_turn(messages),
        in_flight=in_flight(row, datetime.now(UTC)),
    )


async def accept_turn(
    db: AsyncSession,
    *,
    context: StageContext,
    action: engine.Action,
    message: str | None,
    client_rev: int,
) -> AcceptedTurn:
    """Claim the attempt and, for ``answer``, store the message. Commits, or
    refuses and writes nothing."""
    return await _retrying(
        db,
        lambda: _accept_once(
            db, context=context, action=action, message=message, client_rev=client_rev
        ),
    )


async def finish_turn(
    db: AsyncSession,
    *,
    accepted: AcceptedTurn,
    context: StageContext,
    state: PracticeState,
    stage: int,
    reply: Reply,
    completion: StoredScript | None = None,
) -> FinishedTurn:
    """Store the new state and Hoot's reply and commit them together.

    ``completion`` is the script, given when this turn finishes the problem:
    the recap, the XP and the session phase then land in the same commit. On any
    error the caller calls ``release_turn``, which rolls back first.
    """
    # Rule 21: XP is paid by the recorded stage, which only ever drops, one at a time.
    if not accepted.stage - 1 <= stage <= accepted.stage:
        raise ValueError(f"a turn at stage {accepted.stage} cannot be recorded at stage {stage}")
    return await _retrying(
        db,
        lambda: _finish_once(
            db,
            accepted=accepted,
            context=context,
            state=state,
            stage=stage,
            reply=reply,
            completion=completion,
        ),
    )


async def release_turn(db: AsyncSession, *, attempt_id: int, token: int) -> None:
    """Give the claim back after a failed turn. Never raises: that would hide
    the error that got here."""
    try:
        await db.rollback()
        await db.execute(
            update(StageAttempt)
            .where(StageAttempt.attempt_id == attempt_id, StageAttempt.practice_rev == token)
            .values(turn_claimed_at=None, practice_rev=token + 1, updated_at=datetime.now(UTC))
            .execution_options(synchronize_session=False)
        )
        await db.commit()
    except Exception:  # noqa: BLE001 - the claim also expires on its own
        _LOG.exception("apollo_practice_release_failed attempt_id=%s", attempt_id)


async def _retrying(db: AsyncSession, transaction: Callable[[], Awaitable[_Result]]) -> _Result:
    """Redo ``transaction`` when another writer took its turn index."""
    for tried in count(1):
        try:
            return await transaction()
        except IntegrityError as exc:
            await db.rollback()
            if tried == _TRIES or not _is_turn_index_collision(exc):
                raise
            _LOG.warning("apollo_practice_turn_index_taken try=%d", tried)
    raise AssertionError("unreachable")  # pragma: no cover


def _is_turn_index_collision(exc: IntegrityError) -> bool:
    cause = str(exc.orig).lower()  # without the SQL, which always names turn_index
    return "unique" in cause and "turn_index" in cause


async def _accept_once(
    db: AsyncSession,
    *,
    context: StageContext,
    action: engine.Action,
    message: str | None,
    client_rev: int,
) -> AcceptedTurn:
    attempt_id = context.attempt_id
    assert attempt_id is not None  # a stage session has a current attempt
    now = datetime.now(UTC)
    claimed: Any = (
        await db.execute(
            update(StageAttempt)
            .where(
                StageAttempt.attempt_id == attempt_id,
                StageAttempt.practice_rev == client_rev,
                StageAttempt.practice_completed_at.is_(None),
                or_(
                    StageAttempt.turn_claimed_at.is_(None),
                    StageAttempt.turn_claimed_at < now - PRACTICE_TURN_STALE_AFTER,  # type: ignore[arg-type]  # untyped column
                ),
            )
            .values(turn_claimed_at=now, practice_rev=client_rev + 1, updated_at=now)
            .returning(
                StageAttempt.practice_state,
                StageAttempt.stage,
                StageAttempt.started_stage,
                StageAttempt.opened_at,
            )
            .execution_options(synchronize_session=False)
        )
    ).one_or_none()
    if claimed is None:
        await _refuse_claim(db, context=context)

    # The route guard read the status before the claim; the session may have ended since.
    owner = (
        await db.execute(
            select(TutoringSession.status, TutoringSession.id, ProblemAttempt.user_id)
            .join(ProblemAttempt, ProblemAttempt.session_id == TutoringSession.id)
            .where(ProblemAttempt.id == attempt_id)
        )
    ).one()
    session_id = int(owner.id)
    if owner.status != SessionStatus.active.value:
        await db.rollback()
        guards.refuse(SessionClosedError(), session_id=session_id, stage=claimed.stage)

    state = load_state(claimed.practice_state)
    last = await _last_message(db, attempt_id)
    pending = last is not None and last.role == "student"
    code = engine.refuse(
        action,
        stage=claimed.stage,
        opened=claimed.opened_at is not None,
        turns=state.turns if state else 0,
        pending=pending,
    )
    if code is not None:
        await db.rollback()
        guards.refuse(
            _REFUSALS[code](practice=await current_view(db, attempt_id)),
            session_id=session_id,
            stage=claimed.stage,
        )

    student_message = None
    if action == "answer":
        assert message is not None
        row = await _insert_message(
            db,
            session_id=session_id,
            course_id=context.course_id,
            attempt_id=attempt_id,
            role="student",
            content=message,
        )
        student_message = _public(row)
    elif action == "retry" and last is not None:
        student_message = _public(last)
    await db.commit()
    _LOG.info(
        "apollo_practice_accepted session_id=%s attempt_id=%s action=%s rev=%s",
        session_id,
        attempt_id,
        action,
        client_rev + 1,
    )
    return AcceptedTurn(
        token=client_rev + 1,
        state=state,
        stage=claimed.stage,
        started_stage=claimed.started_stage,
        opened=claimed.opened_at is not None,
        student_message=student_message,
        session_id=session_id,
        user_id=str(owner.user_id),
    )


async def _finish_once(
    db: AsyncSession,
    *,
    accepted: AcceptedTurn,
    context: StageContext,
    state: PracticeState,
    stage: int,
    reply: Reply,
    completion: StoredScript | None,
) -> FinishedTurn:
    attempt_id, problem_id = context.attempt_id, context.problem_id
    assert attempt_id is not None and problem_id is not None
    now = datetime.now(UTC)
    xp = 0
    recap = None
    completed: dict[str, Any] = {}
    if completion is not None:
        repeat = await finish.is_repeat(
            db,
            user_id=accepted.user_id,
            problem_id=problem_id,
            stage=stage,
            attempt_id=attempt_id,
        )
        xp = finish.practice_xp(stage, str(context.difficulty), repeat)
        recap = finish.build_recap(
            state, completion, stage, accepted.started_stage, xp, repeat, implemented_stages()
        )
        state = state.model_copy(update={"recap": recap})
        completed = {"practice_completed_at": now, "xp_awarded": xp}

    written: Result[Any] = await db.execute(
        update(StageAttempt)
        .where(
            StageAttempt.attempt_id == attempt_id,
            StageAttempt.practice_rev == accepted.token,
            StageAttempt.practice_completed_at.is_(None),
        )
        .values(
            practice_state=dump_state(state),
            stage=stage,
            practice_rev=accepted.token + 1,
            turn_claimed_at=None,
            opened_at=func.coalesce(StageAttempt.opened_at, now),
            updated_at=now,
            **completed,
        )
        .returning(StageAttempt.attempt_id)
        .execution_options(synchronize_session=False)
    )
    if written.one_or_none() is None:
        await db.rollback()
        guards.refuse(
            PracticeTurnConflictError(practice=await current_view(db, attempt_id)),
            session_id=accepted.session_id,
            stage=stage,
        )
    row = await _insert_message(
        db,
        session_id=accepted.session_id,
        course_id=context.course_id,
        attempt_id=attempt_id,
        role="apollo",
        content=reply.content,
        metadata={
            "intent": "hoot_tutor",
            "tutor": {
                "step": reply.step,
                "action": reply.action,
                "citations": reply.citations,
                "usage": reply.usage,
                "fallback": reply.fallback,
            },
        },
    )
    reply_id = int(row.id)
    progress = None
    if completion is not None:
        award = await apply_xp(
            db=db,
            user_id=accepted.user_id,
            course_id=context.course_id,
            xp_delta=xp,
            commit=False,
        )
        progress = finish.progress_envelope(
            xp_earned=xp, xp_before=award["xp_before"], xp_after=award["xp_after"]
        )
        await db.execute(
            update(TutoringSession)
            .where(TutoringSession.id == accepted.session_id)
            .values(phase=SessionPhase.REPORT.value, updated_at=now)
            .execution_options(synchronize_session=False)
        )
    await db.commit()
    _LOG.info(
        "apollo_practice_finished_turn attempt_id=%s rev=%s completed=%s xp=%s",
        attempt_id,
        accepted.token + 1,
        completion is not None,
        xp,
    )
    return FinishedTurn(reply_id=reply_id, rev=accepted.token + 1, progress=progress, recap=recap)


async def _refuse_claim(db: AsyncSession, *, context: StageContext) -> NoReturn:
    """Say why the claim matched no row."""
    attempt_id = context.attempt_id
    assert attempt_id is not None
    await db.rollback()
    row = await _view_row(db, attempt_id)
    session_id: int = (
        await db.execute(select(ProblemAttempt.session_id).where(ProblemAttempt.id == attempt_id))
    ).scalar_one()
    if row.practice_completed_at is not None:
        state = load_state(row.practice_state)
        assert state is not None and state.recap is not None  # written with the marker
        recap = await finish.serve_recap(
            db,
            state.recap,
            user_id=row.user_id,
            course_id=context.course_id,
            concept_id=context.concept_id,
            difficulty=context.difficulty,
            progress=await finish.read_progress(
                db, user_id=row.user_id, course_id=context.course_id
            ),
        )
        guards.refuse(
            PracticeFinishedError(practice=await current_view(db, attempt_id), recap=recap),
            session_id=session_id,
            stage=context.stage,
        )
    if in_flight(row, datetime.now(UTC)):
        guards.refuse(PracticeTurnInProgressError(), session_id=session_id, stage=context.stage)
    guards.refuse(
        PracticeTurnConflictError(practice=await current_view(db, attempt_id)),
        session_id=session_id,
        stage=context.stage,
    )


async def _view_row(db: AsyncSession, attempt_id: int) -> Any:
    """Columns, not the ORM object: the identity map may hold an older row."""
    result: Result[Any] = await db.execute(
        select(
            StageAttempt.user_id,
            StageAttempt.practice_state,
            StageAttempt.practice_rev,
            StageAttempt.stage,
            StageAttempt.started_stage,
            StageAttempt.opened_at,
            StageAttempt.practice_completed_at,
            StageAttempt.turn_claimed_at,
        ).where(StageAttempt.attempt_id == attempt_id)
    )
    return result.one()


async def current_view(db: AsyncSession, attempt_id: int) -> dict[str, Any]:
    """The ``practice`` object as the database holds it now."""
    last = await _last_message(db, attempt_id)
    return view_of(await _view_row(db, attempt_id), [] if last is None else [last])


async def _last_message(db: AsyncSession, attempt_id: int) -> Any:
    result: Result[Any] = await db.execute(
        select(
            TutoringMessage.id,
            TutoringMessage.role,
            TutoringMessage.content,
            TutoringMessage.turn_index,
        )
        .where(TutoringMessage.attempt_id == attempt_id)
        .order_by(TutoringMessage.turn_index.desc())
        .limit(1)
    )
    return result.first()


def _public(row: Any) -> dict[str, Any]:
    return {"id": int(row.id), "turn_index": int(row.turn_index), "content": row.content}


async def _next_turn_index(db: AsyncSession, session_id: int) -> int:
    last = await db.scalar(
        select(func.max(TutoringMessage.turn_index)).where(TutoringMessage.session_id == session_id)
    )
    return 0 if last is None else int(last) + 1


async def _insert_message(
    db: AsyncSession,
    *,
    session_id: int,
    course_id: int,
    attempt_id: int,
    role: str,
    content: str,
    metadata: dict[str, Any] | None = None,
) -> TutoringMessage:
    """The stage row lock taken first keeps this attempt's turns off each other's index."""
    row = TutoringMessage(  # type: ignore[no-untyped-call]  # its __init__ is unannotated
        session_id=session_id,
        course_id=course_id,
        attempt_id=attempt_id,
        role=role,
        content=content,
        turn_index=await _next_turn_index(db, session_id),
        message_metadata=metadata,
    )
    db.add(row)
    await db.flush()
    return row
