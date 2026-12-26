from __future__ import annotations

import logging
from collections.abc import Callable
from hashlib import sha256
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from apollo.agent.structured_llm import error_frames, error_label
from auth import AuthContext, resolve_auth_context
from inputs.speech import limits
from inputs.speech.secret import mint_transcription_secret, speech_available

NOTICE_VERSION = "voice-2"

log = logging.getLogger(__name__)


class TokenRequest(BaseModel):
    search_space_id: int = Field(..., gt=0)
    notice: str | None = None


def create_speech_router(require_course_membership: Callable[..., AuthContext]) -> APIRouter:
    router = APIRouter(prefix="/speech")

    @router.get("/status")
    def status(request: Request) -> dict[str, bool]:
        resolve_auth_context(request)
        return {"available": speech_available()}

    @router.post("/token")
    def token(payload: TokenRequest, request: Request, response: Response) -> dict[str, Any]:
        auth = require_course_membership(request, search_space_id=payload.search_space_id)
        if payload.notice != NOTICE_VERSION:
            raise HTTPException(status_code=403, detail="notice_required")
        if not speech_available():
            raise HTTPException(status_code=503, detail="speech_unavailable")
        if not limits.token_window.admit(auth.user_id):
            raise HTTPException(status_code=429, detail="rate_limited")
        try:
            secret = mint_transcription_secret(sha256(auth.user_id.encode()).hexdigest())
        except (httpx.HTTPError, ValueError, KeyError) as exc:
            log.error(
                "Minting a transcription secret failed: error=%s kind=%s at=%s",
                *error_label(exc),
                error_frames(exc),
            )
            raise HTTPException(status_code=503, detail="speech_unavailable") from exc
        response.headers["Cache-Control"] = "no-store"
        return secret

    return router
