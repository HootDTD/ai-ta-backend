"""Routes under /apollo that serve the Exam only."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.auth_deps import require_session_owner
from apollo.stages.exam.message import accept_exam_message
from auth import AuthContext
from database.session import get_db_session

router = APIRouter(tags=["apollo-exam"])


class ExamMessageRequest(BaseModel):
    message: str


@router.post("/sessions/{session_id}/exam/message")
async def exam_message(
    session_id: int,
    body: ExamMessageRequest,
    db: AsyncSession = Depends(get_db_session),
    _auth: AuthContext = Depends(require_session_owner),
) -> dict[str, Any]:
    return await accept_exam_message(db, session_id=session_id, message=body.message)
