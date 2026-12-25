"""A practice turn as Server-Sent Events (contracts 6.4).

The turn runs on a detached task with its own session, as
``apollo/handlers/chat_stream`` runs a teaching turn, so a dropped connection
finishes server-side. That module's frame helpers are reused; this is the only
practice file that imports it.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import Request
from fastapi.encoders import jsonable_encoder

from apollo.agent.structured_llm import StructuredLLMError
from apollo.handlers.chat_stream import (
    _BACKGROUND_TURNS,
    _GENERIC_ERROR_BODY,
    EVENT_COMPLETE,
    EVENT_ERROR,
    TurnSessionOpener,
    _error_event,
    _error_frame,
    _release_background_turn,
    sse_frame,
)
from apollo.stages.guards import StageContext
from apollo.stages.practice import engine, turn

_LOG = logging.getLogger(__name__)


def _log_failed_turn(attempt_id: int | None, exc: Exception) -> None:
    # A failed call's detail and provider exception can repeat the student's
    # message, so a traceback that would print them is left out.
    cause: BaseException | None = exc
    while cause is not None and not isinstance(cause, StructuredLLMError):
        cause = cause.__cause__ or cause.__context__
    _LOG.warning(
        "apollo_practice_stream_turn_failed attempt_id=%s error=%s kind=%s",
        attempt_id,
        type(exc).__name__,
        cause.kind if cause else "none",
        exc_info=cause is None,
    )


async def stream_turn(
    *,
    request: Request,
    open_session: TurnSessionOpener,
    context: StageContext,
    action: engine.Action,
    message: str | None,
    rev: int,
) -> AsyncIterator[str]:
    """Frames of one turn: ``turn.run_turn``'s events, then exactly one terminal frame."""
    # (event, data) from the turn; (error, exception) or (None, None) when it stops.
    queue: asyncio.Queue[tuple[str | None, Any]] = asyncio.Queue()

    async def _run() -> None:
        try:
            async with open_session() as db:
                await turn.run_turn(
                    db,
                    context=context,
                    action=action,
                    message=message,
                    rev=rev,
                    emit=lambda event, data: queue.put_nowait((event, data)),
                )
        except Exception as exc:  # noqa: BLE001 - surfaced as an in-band error event
            _log_failed_turn(context.attempt_id, exc)
            queue.put_nowait((EVENT_ERROR, exc))
        finally:
            queue.put_nowait((None, None))

    task = asyncio.create_task(_run())
    _BACKGROUND_TURNS.add(task)
    task.add_done_callback(_release_background_turn)

    while True:
        event, data = await queue.get()
        if event is None:  # the task died on a BaseException
            yield sse_frame(EVENT_ERROR, _error_event(500, dict(_GENERIC_ERROR_BODY)))
            return
        if event == EVENT_ERROR:
            status, body = await _error_frame(request, data)
            yield sse_frame(EVENT_ERROR, _error_event(status, body))
            return
        yield sse_frame(event, jsonable_encoder(data))
        if event == EVENT_COMPLETE:
            return
