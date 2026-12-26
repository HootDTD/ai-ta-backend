from __future__ import annotations

import inspect
import logging
from hashlib import sha256
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

import auth
import server
from inputs.limiter import SlidingWindow
from inputs.speech import limits
from inputs.speech.secret import CLIENT_SECRETS_URL
from tests.inputs.contract import load_fixture

REQUEST = load_fixture("speech.token-request.json")
SECRET = load_fixture("speech.token.json")
SPEECH_KEY = "sk-speech-4417"
STUDENT, OUTSIDER = "student-2209", "outsider-3310"
client = TestClient(server.app)
pytestmark = pytest.mark.respx(assert_all_called=False)


@pytest.fixture(autouse=True)
def _identity(monkeypatch: pytest.MonkeyPatch) -> None:
    """GoTrue knows every bearer token as a user id except "expired"; the outsider has no course."""

    def get_user(_: str, *, headers: dict[str, str], **__: Any) -> SimpleNamespace:
        token = headers["Authorization"].removeprefix("Bearer ")
        status = 401 if token == "expired" else 200
        return SimpleNamespace(status_code=status, content=b"{}", json=lambda: {"id": token})

    async def has_membership(_: Any, *, user_id: str, search_space_id: int, **__: Any) -> bool:
        return user_id != OUTSIDER and search_space_id == REQUEST["search_space_id"]

    async def no_enrolment(*_: Any, **__: Any) -> bool:
        return False

    monkeypatch.setattr(auth, "_TOKEN_CACHE", {})
    monkeypatch.setattr(auth.requests, "get", get_user)
    monkeypatch.setattr(server, "has_membership", has_membership)
    monkeypatch.setattr(server, "auto_enroll_student_membership", no_enrolment)
    monkeypatch.setattr(limits, "token_window", SlidingWindow(20, 600, clock=lambda: 0))
    monkeypatch.setenv("OPENAI_SPEECH_API_KEY", SPEECH_KEY)


@pytest.fixture(autouse=True)
def provider(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.post(CLIENT_SECRETS_URL).respond(
        json={"value": SECRET["token"], "expires_at": SECRET["expires_at"]}
    )


def bearer(user: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {user}"}


def ask_for_token(user: str = STUDENT, **changes: Any) -> httpx.Response:
    return client.post("/speech/token", json={**REQUEST, **changes}, headers=bearer(user))


def status_for(user: str) -> httpx.Response:
    return client.get("/speech/status", headers=bearer(user))


def assert_refused(response: httpx.Response, status: int, detail: str) -> None:
    assert (response.status_code, response.json()) == (status, {"detail": detail})


def test_a_student_gets_a_secret_that_is_not_cached(provider: respx.Route) -> None:
    response = ask_for_token()
    assert (response.status_code, response.json()) == (200, SECRET)
    assert response.headers["Cache-Control"] == "no-store"
    sent = provider.calls.last.request
    assert sent.headers["OpenAI-Safety-Identifier"] == sha256(STUDENT.encode()).hexdigest()


def test_no_key_token_or_user_is_returned_or_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    response = ask_for_token()
    assert SPEECH_KEY not in response.text + str(response.headers)
    for private in (SPEECH_KEY, SECRET["token"], STUDENT):
        assert private not in caplog.text


def test_refuses_a_caller_who_is_not_signed_in(provider: respx.Route) -> None:
    assert client.get("/speech/status").status_code == 401
    assert client.post("/speech/token", json=REQUEST).status_code == 401
    assert status_for("expired").status_code == 401
    assert ask_for_token("expired").status_code == 401
    assert not provider.called


def test_refuses_a_student_outside_the_course(provider: respx.Route) -> None:
    assert_refused(ask_for_token(OUTSIDER), 403, "Forbidden for this course")
    assert_refused(ask_for_token(search_space_id=7), 403, "Forbidden for this course")
    assert not provider.called


@pytest.mark.parametrize("notice", [None, "voice-0"])
def test_refuses_without_the_current_notice(provider: respx.Route, notice: str | None) -> None:
    assert_refused(ask_for_token(notice=notice), 403, "notice_required")
    assert not provider.called


def test_limits_each_student_to_20(provider: respx.Route) -> None:
    assert [ask_for_token().status_code for _ in range(20)] == [200] * 20
    assert_refused(ask_for_token(), 429, "rate_limited")
    assert provider.call_count == 20
    assert ask_for_token("another-student").status_code == 200


def test_speech_works_on_the_main_key_alone(
    monkeypatch: pytest.MonkeyPatch, provider: respx.Route
) -> None:
    monkeypatch.delenv("OPENAI_SPEECH_API_KEY")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-main")
    assert status_for(OUTSIDER).json() == load_fixture("speech.status.json")
    assert ask_for_token().json() == SECRET
    assert provider.calls.last.request.headers["Authorization"] == "Bearer sk-main"


def test_speech_is_unavailable_with_neither_key(
    monkeypatch: pytest.MonkeyPatch, provider: respx.Route
) -> None:
    monkeypatch.delenv("OPENAI_SPEECH_API_KEY")
    monkeypatch.delenv("OPENAI_API_KEY")
    assert status_for(STUDENT).json() == {"available": False}
    assert_refused(ask_for_token(), 503, "speech_unavailable")
    assert not provider.called


@pytest.mark.parametrize(
    ("reply", "logged"),
    [
        (
            httpx.Response(401, json={"error": f"Incorrect API key: {SPEECH_KEY}"}),
            "HTTPStatusError",
        ),
        (httpx.Response(200, text=f"not json {SPEECH_KEY}"), "JSONDecodeError"),
        (httpx.Response(200, json={"error": SPEECH_KEY}), "KeyError"),
        (httpx.ConnectTimeout(SPEECH_KEY), "ConnectTimeout"),
    ],
)
def test_a_provider_failure_is_reported_without_its_message(
    provider: respx.Route,
    caplog: pytest.LogCaptureFixture,
    reply: httpx.Response | httpx.ConnectTimeout,
    logged: str,
) -> None:
    provider.mock(side_effect=[reply])
    assert_refused(ask_for_token(), 503, "speech_unavailable")
    assert f"error={logged}" in caplog.text
    assert SPEECH_KEY not in caplog.text


def test_the_handlers_do_not_run_on_the_event_loop() -> None:
    speech = [route for route in server.app.routes if route.path.startswith("/speech/")]
    assert len(speech) == 2
    assert not any(inspect.iscoroutinefunction(route.endpoint) for route in speech)
