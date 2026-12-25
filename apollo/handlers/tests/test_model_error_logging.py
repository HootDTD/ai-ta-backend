"""A failed model call is logged by its class and kind only, at every level."""

from __future__ import annotations

import logging
import re
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apollo import api
from apollo.agent.structured_llm import StructuredLLMError
from apollo.auth_deps import require_session_owner
from apollo.errors import SessionFrozenError
from apollo.handlers import chat, intent
from apollo.handlers import chat_stream as cs
from apollo.overseer import diagnostic
from apollo.parser import parser_llm
from database.session import get_db_session

pytestmark = pytest.mark.unit

_MARKER = "zebra-marker"
_SAID = f"{_MARKER} I think it is about 4"


class BadRequestError(Exception):
    """A provider error carrying the marker."""


def _assert_frame(caplog: pytest.LogCaptureFixture, function: str = "_fails") -> None:
    assert re.search(rf" at=.*test_model_error_logging\.py:\d+ {function}\b", caplog.text)


def _error() -> BadRequestError:
    return BadRequestError(f"400 invalid input: {_SAID}")


def _fails(*args: Any, **kwargs: Any) -> Any:
    raise _error()


@pytest.fixture(autouse=True)
def _every_level(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


def _app() -> FastAPI:
    app = FastAPI()
    app.include_router(api.router)
    api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = lambda: MagicMock()
    app.dependency_overrides[api.get_neo4j_client] = lambda: None
    app.dependency_overrides[require_session_owner] = lambda: MagicMock()
    return app


@asynccontextmanager
async def _null_session():
    yield MagicMock(name="db")


def _structured() -> StructuredLLMError:
    error = StructuredLLMError("bad_request", detail=_SAID)
    error.__cause__ = _error()
    return error


@pytest.mark.parametrize(
    ("make", "label"),
    [
        (_error, "error=BadRequestError kind=none"),
        (_structured, "error=StructuredLLMError kind=bad_request"),
    ],
    ids=["provider", "structured"],
)
async def test_a_failed_stream_turn_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, make: Any, label: str
) -> None:
    error = make()

    async def _turn_fails(**kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(cs, "handle_chat", _turn_fails)

    frames = [
        frame
        async for frame in cs.stream_chat_turn(
            request=SimpleNamespace(app=_app()),  # type: ignore[arg-type]
            neo=None,
            open_session=_null_session,
            session_id=7,
            message=_SAID,
        )
    ]

    assert _MARKER not in "".join(frames)
    assert _MARKER not in caplog.text
    assert f"apollo_chat_stream_turn_failed session_id=7 {label}" in caplog.text
    assert f"apollo_chat_stream_unhandled_turn_error {label}" in caplog.text
    _assert_frame(caplog, "_turn_fails")


def _post_chat(monkeypatch: pytest.MonkeyPatch, error: Exception) -> Any:
    monkeypatch.setattr(api, "guard_teach_route", AsyncMock())

    async def _turn_fails(**kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(api, "handle_chat", _turn_fails)
    # The test client re-raises an error that the route does not handle.
    return TestClient(_app()).post("/apollo/sessions/7/chat", json={"message": _SAID})


def test_a_failed_blocking_turn_answers_500_without_escaping(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    response = _post_chat(monkeypatch, _error())

    assert (response.status_code, response.text) == (500, "Internal Server Error")
    assert _MARKER not in caplog.text
    assert "apollo_chat_turn_failed session_id=7 error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog, "_turn_fails")


def test_a_blocking_turn_error_with_its_own_handler_keeps_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    response = _post_chat(monkeypatch, SessionFrozenError(session_id="7"))

    assert response.status_code == 409
    assert response.json()["error_code"] == "session_frozen"


async def test_a_failed_aside_and_its_apology_log_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("INTERACTION4", "1")
    monkeypatch.delenv("INTERACTION_CONCEPTS", raising=False)

    async def _async_fails(*args: Any, **kwargs: Any) -> None:
        raise _error()

    monkeypatch.setattr(chat, "answer_reference_question", _async_fails)
    monkeypatch.setattr(chat, "_persist_turn", _async_fails)
    db = MagicMock()
    db.rollback = AsyncMock()
    store = MagicMock()
    store.read_graph = AsyncMock(return_value=MagicMock())

    await chat._maybe_execute_reference_aside(
        db=db,
        sess=SimpleNamespace(id=11, course_id=7, metadata_={}),  # type: ignore[arg-type]
        attempt_id=99,
        message=_SAID,
        store=store,
        problem=MagicMock(),
        ask_hoot=True,
    )

    assert _MARKER not in caplog.text
    for event in ("apollo_reference_question_failed", "apollo_reference_question_apology"):
        (record,) = [r for r in caplog.records if r.getMessage().startswith(event)]
        assert "error=BadRequestError kind=none" in record.getMessage()
        assert re.search(r"test_model_error_logging\.py:\d+ _async_fails", record.getMessage())


def test_a_failed_intent_check_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(intent, "cheap_chat", _fails)

    verdict = intent.classify_intent(
        utterance=_SAID, history=[], concept=MagicMock(concept_id="c", subject_id="s")
    )

    assert verdict.intent == "teaching"
    assert _MARKER not in caplog.text
    assert "intent classifier soft-fail: error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog)


def test_a_failed_triviality_check_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(parser_llm, "cheap_chat", _fails)
    concept = SimpleNamespace(concept_id="c", subject_id="s")

    assert parser_llm._classify_teaching(_SAID, concept) == (False, 0.0)  # type: ignore[arg-type]
    assert _MARKER not in caplog.text
    assert "triviality classifier soft-fail: error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog)


def _diagnose(**overrides: Any) -> None:
    arguments: dict[str, Any] = {
        "coverage": {},
        "reference_steps": [],
        "problem_text": "find P2",
        "rubric": {},
    }
    diagnostic.generate_diagnostic(**(arguments | overrides))


def test_a_failed_report_call_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(diagnostic, "bounded_client", _fails)

    _diagnose(student_utterances=[_SAID])

    assert _MARKER not in caplog.text
    assert "diagnostic LLM soft-fail: error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog)


def test_an_unusable_report_reply_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(diagnostic, "build_topic_narrative_prompt", lambda *a, **k: ("s", "u"))
    monkeypatch.setattr(diagnostic, "_parse_topic_feedback", _fails)
    monkeypatch.setattr(diagnostic, "bounded_client", MagicMock())
    monkeypatch.setattr(diagnostic, "_legacy_narrative", lambda *a, **k: "narrative")

    _diagnose(topic_score=MagicMock())

    assert _MARKER not in caplog.text
    assert "diagnostic JSON soft-fail: error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog)


def test_an_unexpected_report_failure_logs_the_class_only(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(diagnostic, "_generate_diagnostic", _fails)

    _diagnose()

    assert _MARKER not in caplog.text
    assert "diagnostic unexpected soft-fail: error=BadRequestError kind=none" in caplog.text
    _assert_frame(caplog)
