from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from apollo.agent.structured_llm import error_frames, error_label
from auth import AuthContext
from inputs.live import limits
from inputs.live.observe import observe
from inputs.live.schema import ObserveRequest

log = logging.getLogger(__name__)


def create_live_router(require_course_membership: Callable[..., AuthContext]) -> APIRouter:
    router = APIRouter(prefix="/live", route_class=limits.CappedBodyRoute)

    @router.post("/observe")
    def post_observe(payload: ObserveRequest, request: Request) -> StreamingResponse:
        auth = require_course_membership(request, search_space_id=payload.search_space_id)
        if not limits.observation_window.admit(auth.user_id):
            raise HTTPException(status_code=429, detail="rate_limited")
        return StreamingResponse(
            _events(payload),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    return router


def _events(request: ObserveRequest) -> Iterator[str]:
    try:
        observation = observe(request)
    except Exception as exc:
        log.error(
            "Observing the work failed: error=%s kind=%s at=%s",
            *error_label(exc),
            error_frames(exc),
        )
        yield _sse_event("error", {"seq": request.seq, "code": "observation_failed"})
        return
    if observation.action == "quiet":
        yield _sse_event("quiet", {"seq": request.seq})
        return
    yield _sse_event(
        "reaction",
        {
            "seq": request.seq,
            "kind": observation.action,
            "text": observation.text,
            "target": observation.target,
        },
    )


def _sse_event(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
