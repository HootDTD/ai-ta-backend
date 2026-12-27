from __future__ import annotations

from collections.abc import Callable, Coroutine
from typing import Any

from fastapi import HTTPException, Request, Response
from fastapi.routing import APIRoute
from starlette.types import Message

from inputs.limiter import SlidingWindow

BODY_BYTES = 4_000_000
OBSERVATIONS_PER_STUDENT = 60
WINDOW_S = 600

observation_window = SlidingWindow(OBSERVATIONS_PER_STUDENT, WINDOW_S)


class CappedBodyRoute(APIRoute):
    """Refuses a body over ``BODY_BYTES`` as it arrives, before it is parsed."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handle = super().get_route_handler()

        async def handle_capped(request: Request) -> Response:
            received = 0

            async def receive() -> Message:
                nonlocal received
                message = await request.receive()
                received += len(message.get("body", b""))
                if received > BODY_BYTES:
                    raise HTTPException(status_code=413, detail="body_too_large")
                return message

            return await handle(Request(request.scope, receive))

        return handle_capped
