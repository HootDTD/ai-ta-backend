"""The real app, for the full-stack specs of ``ai-ta-student-ui``.

Sign-in, retrieval and every model call are scripted. Membership, chats and stored work are
real, in the local Supabase database of ``supabase/config.toml`` (``supabase db start``).
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import NAMESPACE_URL, uuid5

import pytest
from pydantic import BaseModel
from sqlalchemy import text

import auth
from database.session import get_async_session, run_async
from inputs.speech import routes as speech_routes
from server import app
from tests.inputs import model_client
from tests.inputs.contract import load_fixture
from tests.inputs.pipeline import ScriptedModels

os.environ |= {
    "SUPABASE_DB_URL": "postgresql+asyncpg://postgres:postgres@127.0.0.1:57322/postgres",
    "SUPABASE_URL": "http://sign-in.invalid",
    "SUPABASE_API_KEY": "scripted",
    "OPENAI_API_KEY": "scripted",
}

STRUCTURED_REPLIES = {
    "Reading": model_client.READING,
    "Observation": {"action": "quiet", "text": "", "target": None},
    "AskedObservation": {
        "action": "hint",
        "text": load_fixture("live.reaction.json")["text"],
        "target": None,
    },
}
ENROL = (
    "INSERT INTO auth.users (id, email) VALUES (:user_id, :email) ON CONFLICT DO NOTHING",
    "INSERT INTO app.courses (name, slug, subject_name) "
    "VALUES ('Fluid Mechanics', 'e2e-fluids', 'Fluids') ON CONFLICT DO NOTHING",
    "INSERT INTO app.course_memberships (user_id, course_id, role) "
    "SELECT :user_id, id, 'student' FROM app.courses WHERE slug = 'e2e-fluids' "
    "ON CONFLICT DO NOTHING",
)


class SignIn(BaseModel):
    email: str


def get_user(_: str, *, headers: dict[str, str], **__: Any) -> SimpleNamespace:
    token = headers["Authorization"].removeprefix("Bearer ")
    return SimpleNamespace(status_code=200, content=b"{}", json=lambda: {"id": token})


async def enrol(user_id: str, email: str) -> None:
    async with get_async_session() as db_session:
        for statement in ENROL:
            await db_session.execute(text(statement), {"user_id": user_id, "email": email})
        await db_session.commit()


patch = pytest.MonkeyPatch()
patch.setattr(auth.requests, "get", get_user)
patch.setattr(
    speech_routes, "mint_transcription_secret", lambda _: load_fixture("speech.token.json")
)
structured = model_client.install(
    patch,
    lambda request: STRUCTURED_REPLIES[
        request["response_format"]["json_schema"]["schema"]["title"]
    ],
)
models = ScriptedModels(patch, Path(tempfile.mkdtemp()))


@app.post("/auth/v1/token")
def sign_in(credentials: SignIn) -> dict[str, Any]:
    """Signs any email in, as a student of one course. The token is the user id."""
    user_id = str(uuid5(NAMESPACE_URL, credentials.email))
    run_async(enrol(user_id, credentials.email))
    return {
        "access_token": user_id,
        "refresh_token": user_id,
        "expires_in": 3600,
        "user": {"id": user_id, "email": credentials.email},
    }


@app.get("/e2e/model-requests")
def model_requests() -> dict[str, list[dict[str, Any]]]:
    """What the models were sent since the server started."""
    return {"structured": structured.sent, "solver": models.solver_requests}
