"""The only code that reads or writes ``app.chat_message_work``.

Callers use owner sessions, which bypass row security, so every read filters by
owner and course itself.
"""

from __future__ import annotations

import base64
import logging
from collections.abc import Sequence
from typing import Any

from sqlalchemy import Row, Select, select
from sqlalchemy.exc import ProgrammingError
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import ChatMessage, ChatMessageWork, ChatSession
from inputs.work.limits import PNG_DATA_URL_PREFIX
from inputs.work.schema import WorkIn

log = logging.getLogger(__name__)

_UNDEFINED_TABLE = "42P01"


async def save_work(
    db_session: AsyncSession, *, message: ChatMessage, work: WorkIn, reading: dict[str, Any]
) -> None:
    """Store the work of ``message``, a flushed user turn of the caller's own chat."""
    sketch = work.sketch
    db_session.add(
        ChatMessageWork(
            message_id=message.id,
            course_id=message.course_id,
            chat_session_id=message.chat_session_id,
            speech=[item.model_dump() for item in work.speech],
            ink=[item.model_dump() for item in work.ink],
            sketch_png=sketch
            and base64.b64decode(sketch.data_url.removeprefix(PNG_DATA_URL_PREFIX)),
            sketch_width=sketch and sketch.width,
            sketch_height=sketch and sketch.height,
            reading=reading,
        )
    )
    await db_session.flush()


async def _read(db_session: AsyncSession, statement: Select[Any]) -> Sequence[Row[Any]]:
    """Rows of ``statement``; none on a database that does not have the table yet."""
    try:
        async with db_session.begin_nested():
            return (await db_session.execute(statement)).all()
    except ProgrammingError as exc:
        if getattr(exc.orig, "sqlstate", None) != _UNDEFINED_TABLE:
            raise
        log.warning("chat_message_work is missing, read as no work: %s", type(exc).__name__)
        return []


def _owned_by(statement: Select[Any], user_id: str) -> Select[Any]:
    return statement.join(ChatSession, ChatSession.id == ChatMessage.chat_session_id).where(
        ChatSession.user_id == user_id,
        ChatSession.course_id == ChatMessage.course_id,
    )


async def work_for_chat(
    db_session: AsyncSession, *, chat_session_id: int, user_id: str, course_id: int
) -> dict[int, dict[str, Any]]:
    """What each work turn of the chat sent and how it was read, by message id."""
    rows = await _read(
        db_session,
        _owned_by(
            select(ChatMessageWork).join(ChatMessage, ChatMessage.id == ChatMessageWork.message_id),
            user_id,
        ).where(ChatMessage.chat_session_id == chat_session_id, ChatMessage.course_id == course_id),
    )
    return {
        work.message_id: {
            "speech": work.speech,
            "ink": work.ink,
            "sketch": work.sketch_width
            and {"width": work.sketch_width, "height": work.sketch_height},
            "reading": work.reading,
        }
        for (work,) in rows
    }


async def latest_reading(
    db_session: AsyncSession, *, chat_session_id: int, user_id: str, course_id: int
) -> dict[str, Any] | None:
    """The reading of the chat's last user turn, or None when that turn had no work."""
    rows = await _read(
        db_session,
        _owned_by(
            select(ChatMessageWork.reading)
            .select_from(ChatMessage)
            .outerjoin(ChatMessageWork, ChatMessageWork.message_id == ChatMessage.id),
            user_id,
        )
        .where(
            ChatMessage.chat_session_id == chat_session_id,
            ChatMessage.course_id == course_id,
            ChatMessage.role == "user",
        )
        .order_by(ChatMessage.turn_index.desc())
        .limit(1),
    )
    return rows[0].reading if rows else None


async def sketch_png(
    db_session: AsyncSession, *, chat_id: str, turn_id: str, user_id: str
) -> bytes | None:
    rows = await _read(
        db_session,
        _owned_by(
            select(ChatMessageWork.sketch_png).join(
                ChatMessage, ChatMessage.id == ChatMessageWork.message_id
            ),
            user_id,
        ).where(ChatSession.external_id == chat_id, ChatMessage.external_id == turn_id),
    )
    return rows[0].sketch_png if rows else None
