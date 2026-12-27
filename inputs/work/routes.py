"""``POST /work/read``: a sketch read into typed text, for screens that take typed answers."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field, model_validator
from pydantic_core import PydanticCustomError

from apollo.agent.structured_llm import error_frames, error_label
from auth import AuthContext
from inputs.live.limits import CappedBodyRoute
from inputs.work import limits
from inputs.work.fuse import fuse
from inputs.work.prompts import TYPED_READING_PROMPT
from inputs.work.read import UnreadableWorkError, read_work
from inputs.work.schema import WorkIn

log = logging.getLogger(__name__)


class ReadRequest(BaseModel):
    search_space_id: int = Field(..., gt=0)
    work: WorkIn

    @model_validator(mode="after")
    def has_a_sketch(self) -> ReadRequest:
        if self.work.sketch is None:
            raise PydanticCustomError("sketch_required", "There is no sketch to read")
        return self


def create_work_router(require_course_membership: Callable[..., AuthContext]) -> APIRouter:
    router = APIRouter(prefix="/work", route_class=CappedBodyRoute)

    @router.post("/read")
    async def post_read(
        payload: ReadRequest, request: Request, response: Response
    ) -> dict[str, Any]:
        auth = await run_in_threadpool(
            require_course_membership, request, search_space_id=payload.search_space_id
        )
        if not limits.read_window.admit(auth.user_id):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            reading = await read_work(
                payload.work, [], fuse(payload.work), system=TYPED_READING_PROMPT
            )
        except UnreadableWorkError as exc:
            if not exc.call_failed:
                raise HTTPException(status_code=422, detail="sketch_unreadable") from exc
            log.error(
                "Reading a sketch failed: error=%s kind=%s at=%s",
                *error_label(exc),
                error_frames(exc),
            )
            raise HTTPException(status_code=502, detail="reading_failed") from exc
        response.headers["Cache-Control"] = "no-store"
        return reading.interpretation()

    return router
