"""The sign-in service and course membership, replaced behind the server's real check."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

import auth
import server
from tests.inputs.contract import load_fixture

STUDENT, OUTSIDER = "student-2209", "outsider-3310"
COURSE = load_fixture("speech.token-request.json")["search_space_id"]


def install(monkeypatch: pytest.MonkeyPatch) -> None:
    """GoTrue knows every bearer token as a user id except "expired"; the outsider has no course."""

    def get_user(_: str, *, headers: dict[str, str], **__: Any) -> SimpleNamespace:
        assert_off_the_event_loop()
        token = headers["Authorization"].removeprefix("Bearer ")
        status = 401 if token == "expired" else 200
        return SimpleNamespace(status_code=status, content=b"{}", json=lambda: {"id": token})

    async def has_membership(_: Any, *, user_id: str, search_space_id: int, **__: Any) -> bool:
        return user_id != OUTSIDER and search_space_id == COURSE

    async def no_enrolment(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(auth, "_TOKEN_CACHE", {})
    monkeypatch.setattr(auth.requests, "get", get_user)
    monkeypatch.setattr(server, "has_membership", has_membership)
    monkeypatch.setattr(server, "auto_enroll_student_membership", no_enrolment)


def bearer(user: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {user}"}


def assert_refused(response: httpx.Response, status: int, detail: str) -> None:
    assert (response.status_code, response.json()) == (status, {"detail": detail})


def assert_off_the_event_loop() -> None:
    with pytest.raises(RuntimeError, match="no running event loop"):
        asyncio.get_running_loop()
