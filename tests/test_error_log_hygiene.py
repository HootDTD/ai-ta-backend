"""A failure on a student's turn is logged by its class and place, never by its text."""

from __future__ import annotations

import contextlib
import logging
import re
import sys
from collections.abc import AsyncIterator
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest

import ai.orchestrator as orchestrator
from ai.router import mode, wiring
from ai.router.llm_router import Stage2Decision
from apollo.agent import leakage_judge
from apollo.handlers import chat_stream as cs
from retrieval.reranker import AITARerankerService
from tests.integration.test_chat_keyword_wireup_ask import (
    _bundle_with,
    _wire_ask_pipeline,
    _wire_stream_pipeline,
    client_with_server,
)

pytestmark = pytest.mark.unit

__all__ = ["client_with_server"]

_MARKER = "zebra-marker"
_SAID = f"{_MARKER} I think it is about 4"


class BadRequestError(Exception):
    """A provider error carrying the marker."""


def _fails(*args: Any, **kwargs: Any) -> Any:
    raise BadRequestError(f"400 invalid input: {_SAID}")


async def _async_fails(*args: Any, **kwargs: Any) -> Any:
    raise BadRequestError(f"400 invalid input: {_SAID}")


@pytest.fixture(autouse=True)
def _every_level(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


def _assert_logged(caplog: pytest.LogCaptureFixture, event: str, function: str = "_fails") -> None:
    (record,) = [r for r in caplog.records if r.getMessage().startswith(event)]
    assert "BadRequestError" in record.getMessage()
    assert re.search(rf"test_error_log_hygiene\.py:\d+ {function}\b", record.getMessage())
    assert record.exc_info is None
    assert _MARKER not in caplog.text


def test_the_draft_leak_check(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(leakage_judge, "cheap_chat", _fails)

    verdict = leakage_judge.llm_leakage_judge(
        draft=_SAID,
        concept=SimpleNamespace(concept_id="c", subject_id="s"),  # type: ignore[arg-type]
        history=[],
        kg_summary="",
    )

    assert verdict.leaks is False
    _assert_logged(caplog, "leakage_judge soft-fail")


async def test_the_retrieval_mode_router(caplog: pytest.LogCaptureFixture) -> None:
    decision = await mode.decide_retrieval_mode(
        question=_SAID,
        has_cache=True,
        recent_turns=[],
        cached_titles=[],
        llm_router=SimpleNamespace(classify=_async_fails),  # type: ignore[arg-type]
    )

    assert decision.mode == "FRESH"
    _assert_logged(caplog, "retrieval-mode router failed", "_async_fails")


async def test_router_context_preparation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(wiring, "get_async_session", _fails)

    context = await wiring.prepare_router_context(
        chat_id="c", user_id="u", search_space_id=1, question=_SAID, has_attachments=False
    )

    assert context is None
    _assert_logged(caplog, "router: prepare_router_context failed")


async def test_the_routed_turn_line_omits_the_router_reason(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    reason = f"The student asks about '{_SAID}'"

    async def _classify(*args: Any, **kwargs: Any) -> Stage2Decision:
        return Stage2Decision("conceptual_explainer", "FRESH", 0.9, reason)

    @contextlib.asynccontextmanager
    async def _session() -> AsyncIterator[None]:
        yield None

    monkeypatch.setattr(wiring, "get_async_session", _session)
    monkeypatch.setattr(
        wiring,
        "get_chat_session_for_user",
        AsyncMock(return_value=SimpleNamespace(id=1, course_id=1)),
    )
    monkeypatch.setattr(
        wiring,
        "load_bundle_cache",
        AsyncMock(return_value=SimpleNamespace(visible_docs_hash="h", titles=[])),
    )
    monkeypatch.setattr(wiring, "compute_visible_docs_hash", AsyncMock(return_value="h"))
    monkeypatch.setattr(wiring, "list_recent_turns", AsyncMock(return_value=[]))
    monkeypatch.setattr(wiring, "_get_llm_router", lambda: SimpleNamespace(classify=_classify))

    context = await wiring.prepare_router_context(
        chat_id="c", user_id="u", search_space_id=1, question=_SAID, has_attachments=False
    )

    assert context is not None
    assert context.decision.reason == reason
    assert "router: mode=FRESH llm=True conf=0.90" in caplog.text
    assert _MARKER not in caplog.text


async def test_router_outcome_persistence(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(wiring, "get_async_session", _fails)

    await wiring.persist_turn_outcome(
        chat_id="c",
        user_id="u",
        ctx=MagicMock(),
        bundle=None,
        question=_SAID,
        latency_retrieval_ms=1,
        latency_answer_ms=1,
    )

    _assert_logged(caplog, "router: persist_turn_outcome failed")


def test_the_evaluation_path_relevance_check(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(orchestrator, "check_question_relevance", _fails)
    self = SimpleNamespace(cfg=SimpleNamespace(subject_name="Physics"))

    result = orchestrator.Orchestrator._check_question_relevance(self, _SAID)  # type: ignore[arg-type]

    assert result["relevance"] == "full"
    _assert_logged(caplog, "Subject relevance check failed")


def test_reranking(monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture) -> None:
    library = ModuleType("rerankers")
    library.Document = MagicMock()  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "rerankers", library)
    chunks = [{"content": "an excerpt"}]

    assert (
        AITARerankerService(reranker=SimpleNamespace(rank=_fails)).rerank(_SAID, chunks) == chunks
    )

    _assert_logged(caplog, "Reranking failed")


async def test_an_unrenderable_turn_error(caplog: pytest.LogCaptureFixture) -> None:
    app = SimpleNamespace(exception_handlers={ValueError: _fails})

    status, _ = await cs._error_frame(SimpleNamespace(app=app), ValueError())  # type: ignore[arg-type]

    assert status == 500
    _assert_logged(caplog, "apollo_chat_stream_error_render_failed")


def _router_context() -> SimpleNamespace:
    return SimpleNamespace(decision=SimpleNamespace(mode="FRESH", reason="test"), cached=None)


_ASK_CASES = [
    ("parse_question", _fails, "Question parsing failed", "_fails"),
    ("solve_with_bundle", _fails, "qa ask pipeline failed", "_fails"),
    ("_load_memory_and_append_user_turn", _fails, "Failed to load chat memory", "_fails"),
    ("_append_assistant_turn_and_refresh", _fails, "Failed to persist assistant turn", "_fails"),
    ("router:prepare_router_context", _async_fails, "Router context preparation", "_async_fails"),
    ("router:persist_turn_outcome", _async_fails, "Router outcome persistence", "_async_fails"),
]


def _break(server: Any, monkeypatch: pytest.MonkeyPatch, name: str, broken: Any) -> None:
    if name.startswith("router:"):
        if name == "router:persist_turn_outcome":

            async def _prepared(**kwargs: Any) -> SimpleNamespace:
                return _router_context()

            monkeypatch.setattr(wiring, "prepare_router_context", _prepared)
        monkeypatch.setattr(wiring, name.removeprefix("router:"), broken)
    else:
        monkeypatch.setattr(server, name, broken)


@pytest.mark.parametrize(("name", "broken", "event", "function"), _ASK_CASES)
def test_ask(
    client_with_server: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
    broken: Any,
    event: str,
    function: str,
) -> None:
    client, server = client_with_server
    _wire_ask_pipeline(server, monkeypatch, bundle=_bundle_with([]), assistant_turns=[])
    if not name.startswith("router:"):
        monkeypatch.setattr(server, "_prepare_router_context_sync", lambda **kwargs: None)
    _break(server, monkeypatch, name, broken)

    client.post(
        "/ask", json={"question": _SAID, "chat_id": "c1", "search_space_id": 1, "attachments": []}
    )

    _assert_logged(caplog, event, function)


_STREAM_CASES = [
    ("parse_question", "Question parsing failed"),
    ("solve_with_bundle_stream", "SSE ask pipeline failed"),
    ("_load_memory_and_append_user_turn", "Failed to load chat memory"),
    ("_append_assistant_turn_and_refresh", "Failed to persist assistant turn"),
]


@pytest.mark.parametrize(("name", "event"), _STREAM_CASES)
def test_ask_stream(
    client_with_server: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    name: str,
    event: str,
) -> None:
    client, server = client_with_server
    _wire_stream_pipeline(server, monkeypatch, bundle=_bundle_with([]), assistant_turns=[])
    monkeypatch.setattr(server, name, _fails)

    body = {"question": _SAID, "chat_id": "c1", "search_space_id": 1, "attachments": []}
    with client.stream("POST", "/ask/stream", json=body) as response:
        "".join(response.iter_text())

    _assert_logged(caplog, event)


def test_the_error_turn_that_cannot_be_stored(
    client_with_server: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    client, server = client_with_server
    _wire_stream_pipeline(server, monkeypatch, bundle=_bundle_with([]), assistant_turns=[])
    monkeypatch.setattr(server, "solve_with_bundle_stream", _fails)
    monkeypatch.setattr(server, "_append_assistant_turn_and_refresh", _fails)

    body = {"question": _SAID, "chat_id": "c1", "search_space_id": 1, "attachments": []}
    with client.stream("POST", "/ask/stream", json=body) as response:
        "".join(response.iter_text())

    _assert_logged(caplog, "Failed to persist assistant error turn")
