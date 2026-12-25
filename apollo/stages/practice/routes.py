"""Routes under /apollo that serve the practice stages only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.auth_deps import require_session_owner
from apollo.handlers.chat_stream import (
    MEDIA_TYPE,
    STREAM_HEADERS,
    TurnSessionOpener,
    get_turn_session_opener,
)
from apollo.stages.guards import StageContext, require_stage_session
from apollo.stages.model import PRACTICE_STAGES
from apollo.stages.practice import engine, stream, turn
from auth import AuthContext
from database.session import get_db_session

router = APIRouter(tags=["apollo-practice"])


class PracticeTurnRequest(BaseModel):
    action: engine.Action
    message: str | None = None  # read for ``answer`` only
    rev: int  # the ``practice.rev`` the client last saw


async def _guard(db: AsyncSession, session_id: int) -> StageContext:
    return await require_stage_session(
        db, session_id=session_id, stages=PRACTICE_STAGES, write=True
    )


@router.post("/sessions/{session_id}/practice/turn")
async def practice_turn(
    session_id: int,
    body: PracticeTurnRequest,
    db: AsyncSession = Depends(get_db_session),
    _auth: AuthContext = Depends(require_session_owner),
) -> dict[str, Any]:
    return await turn.run_turn(
        db,
        context=await _guard(db, session_id),
        action=body.action,
        message=body.message,
        rev=body.rev,
        emit=lambda event, data: None,
    )


@router.post("/sessions/{session_id}/practice/turn/stream")
async def practice_turn_stream(
    session_id: int,
    body: PracticeTurnRequest,
    request: Request,
    db: AsyncSession = Depends(get_db_session),
    open_session: TurnSessionOpener = Depends(get_turn_session_opener),
    _auth: AuthContext = Depends(require_session_owner),
) -> StreamingResponse:
    # Before the stream opens, so that a refusal is a real status.
    context = await _guard(db, session_id)
    # The turn runs on its own session; do not pin this one for the whole stream.
    await db.rollback()
    return StreamingResponse(
        stream.stream_turn(
            request=request,
            open_session=open_session,
            context=context,
            action=body.action,
            message=body.message,
            rev=body.rev,
        ),
        media_type=MEDIA_TYPE,
        headers=STREAM_HEADERS,
    )
