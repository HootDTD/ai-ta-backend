"""A work turn of ``/ask/stream``: read before it is stored, stored before it is answered."""

from __future__ import annotations

import base64
import logging
import re
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import error_frames, error_label
from database.models import ChatMessage
from inputs.work.context import tutor_hint, work_images
from inputs.work.fuse import fuse
from inputs.work.prompts import TUTOR_PROMPT
from inputs.work.read import UnreadableWorkError, read_work
from inputs.work.reading import Reading, corrected_reading, retrieval_query
from inputs.work.schema import WorkIn
from inputs.work.store import save_work

log = logging.getLogger(__name__)

PHOTO_DATA_URL = re.compile(r"data:image/(?:png|jpeg|webp|gif);base64,(.+)", re.DOTALL)
ERROR_MESSAGES = {
    "invalid_attachment": "[error] An attached image could not be read.",
    "sketch_unreadable": "[error] The sketch could not be read.",
    "pipeline_failed": "[error] Hoot could not finish this answer.",
}


class InvalidPhotoError(Exception):
    """An attachment is not an image the models can be shown."""


@dataclass(frozen=True)
class WorkTurn:
    question: str
    work: WorkIn
    photos: list[str]
    fused_lines: list[str]
    reading: Reading

    @property
    def content(self) -> str:
        """The text of the stored user turn."""
        return self.question or "[sketched question]"

    @property
    def query(self) -> str:
        """The short text that retrieval, the router and scoring run on."""
        return retrieval_query(self.question, self.reading)

    def solver_arguments(self, memory_context: str) -> dict[str, Any]:
        return {
            "hint": tutor_hint(
                question=self.question,
                memory_context=memory_context,
                fused_lines=self.fused_lines,
                reading=self.reading,
            ),
            "system_prompt_override": TUTOR_PROMPT,
            "images": work_images(self.work, self.photos),
        }


async def read_turn(question: str, work: WorkIn, photos: list[str]) -> WorkTurn:
    for photo in photos:
        _check_photo(photo)
    fused_lines = fuse(work)
    if work.confirmed_reading is None:
        reading = await read_work(work, photos, fused_lines)
    else:
        reading = corrected_reading(work.confirmed_reading)
    return WorkTurn(question, work, photos, fused_lines, reading)


async def save_turn(db_session: AsyncSession, *, message: ChatMessage, turn: WorkTurn) -> bool:
    """Store the work beside ``message``. False, with the chat turn kept, when that fails."""
    await db_session.flush()
    try:
        async with db_session.begin_nested():
            await save_work(
                db_session, message=message, work=turn.work, reading=turn.reading.interpretation()
            )
    except SQLAlchemyError as error:
        log.error(
            "Storing the work failed: error=%s kind=%s at=%s",
            *error_label(error),
            error_frames(error),
        )
        return False
    return True


def error_event(error: Exception) -> dict[str, str]:
    """The ``error`` event of a work turn: a fixed text per code, never the error's own."""
    code = "pipeline_failed"
    if isinstance(error, InvalidPhotoError):
        code = "invalid_attachment"
    elif isinstance(error, UnreadableWorkError):
        code = "sketch_unreadable"
    return {"code": code, "message": ERROR_MESSAGES[code]}


def _check_photo(data_url: str) -> None:
    match = PHOTO_DATA_URL.fullmatch(data_url)
    try:
        if match and base64.b64decode(match[1], validate=True):
            return
    except ValueError:
        pass
    raise InvalidPhotoError("the attachment is not a readable image data URL")
