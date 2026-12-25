"""The SSE practice route: the frames, their order, and a dropped connection
(contracts 6.4)."""

from __future__ import annotations

import asyncio
import json
import logging
import re
from types import SimpleNamespace
from typing import Any, cast

import pytest
from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.handlers.chat_stream as chat_stream
from apollo.agent.structured_llm import ErrorKind, StructuredLLMError
from apollo.stages.guards import load_stage_context
from apollo.stages.practice import stream, turn_store
from apollo.stages.practice.tests import _env, _seed
from apollo.stages.practice.tests._model import TurnModel

_Env = _env.Env


def _frames(text: str) -> list[dict[str, Any]]:
    return [
        json.loads(line.removeprefix("data: "))
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


def test_a_turn_is_streamed_as_received_working_reply_complete(env: _Env) -> None:
    seeded = env.seed()

    response = env.turn(seeded.session_id, "open", 0, stream=True)

    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["x-accel-buffering"] == "no"
    frames = _frames(response.text)
    assert [f["event"] for f in frames] == [
        "received",
        "working",
        "working",
        "working",
        "reply",
        "complete",
    ]
    assert frames[0]["session_id"] == seeded.session_id
    assert [f["stage"] for f in frames[1:4]] == ["sources", "writing", "verifying"]
    assert all(f["message"] for f in frames[1:4])
    assert frames[4]["reply"] == frames[5]["payload"]["reply"]


def test_no_reply_frame_before_the_commit(env: _Env, monkeypatch: pytest.MonkeyPatch) -> None:
    """A turn whose commit fails sends no reply, and exactly one terminal frame."""
    seeded = env.seed()

    async def commit_fails(*args: Any, **kwargs: Any) -> turn_store.FinishedTurn:
        raise RuntimeError("commit failed")

    monkeypatch.setattr(turn_store, "finish_turn", commit_fails)

    frames = _frames(env.turn(seeded.session_id, "open", 0, stream=True).text)

    events = [f["event"] for f in frames]
    assert "reply" not in events
    assert "complete" not in events
    assert events.count("error") == 1
    assert events[-1] == "error"
    assert frames[-1]["status"] == 500
    assert "commit failed" not in json.dumps(frames[-1])
    assert env.messages(seeded.session_id) == []


def test_dropped_connection_still_finishes_the_turn(env: _Env) -> None:
    """A client that leaves after the first frame loses nothing."""
    seeded = env.seed()
    request = cast(Request, SimpleNamespace(app=env.app))

    async def _drop(db: AsyncSession) -> None:
        context = await load_stage_context(db, session_id=seeded.session_id)
        await db.rollback()
        frames = stream.stream_turn(
            request=request,
            open_session=env.sessions,
            context=context,
            action="open",
            message=None,
            rev=0,
        )
        assert "event: received" in await anext(frames)
        await frames.aclose()  # type: ignore[attr-defined]  # an async generator
        await asyncio.gather(*chat_stream._BACKGROUND_TURNS)

    env.run(_drop)

    assert env.messages(seeded.session_id) == [("apollo", "Keep going.")]


def test_complete_payload_equals_the_json_route(
    monkeypatch: pytest.MonkeyPatch, model: TurnModel, no_sources: None
) -> None:
    """The same turns through either route give the same body, recap included."""
    bodies: list[dict[str, Any]] = []
    for streamed in (False, True):
        with _env.open_env(monkeypatch) as env:
            seeded = env.seed()
            rev = env.turn(seeded.session_id, "open", 0).json()["practice"]["rev"]
            rev = env.turn(seeded.session_id, "answer", rev, _seed.ANSWERS[0]).json()["practice"][
                "rev"
            ]
            last = env.turn(seeded.session_id, "answer", rev, _seed.ANSWERS[1], stream=streamed)
            bodies.append(_frames(last.text)[-1]["payload"] if streamed else last.json())

    assert bodies[0] == bodies[1]
    assert set(bodies[0]) == {"reply", "practice", "recap"}


def test_a_turn_that_is_cancelled_still_ends_the_stream(env: _Env, model: TurnModel) -> None:
    """Contracts 6.4: exactly one terminal frame, whatever stopped the turn."""
    seeded = env.seed()
    model.replies.append(asyncio.CancelledError())

    frames = _frames(env.turn(seeded.session_id, "open", 0, stream=True).text)

    assert [f["event"] for f in frames].count("error") == 1
    assert (frames[-1]["event"], frames[-1]["status"]) == ("error", 500)
    assert env.messages(seeded.session_id) == []


_QUOTED = "zebra-marker I think it is about 4"


def _quoting(kind: ErrorKind) -> StructuredLLMError:
    """A failed call as ``call_structured`` raises it when the model or the
    provider repeats the student's message."""
    error = StructuredLLMError(kind, detail=f"cannot help with: {_QUOTED}")
    if kind == "bad_request":
        error.__cause__ = ValueError(f"400 invalid input: {_QUOTED}")
    return error


@pytest.mark.parametrize("call", ["judge", "writer"])
@pytest.mark.parametrize("kind", ["refusal", "bad_request"])
def test_a_failed_model_call_never_logs_what_it_quoted(
    env: _Env, model: TurnModel, caplog: pytest.LogCaptureFixture, call: str, kind: ErrorKind
) -> None:
    """A refusal's text and a provider's error text can repeat the student's
    message, so the log gets the class and the kind only."""
    seeded = env.seed()
    rev = env.turn(seeded.session_id, "open", 0).json()["practice"]["rev"]
    (model.judged if call == "judge" else model.replies).append(_quoting(kind))

    with caplog.at_level(logging.INFO):
        frames = _frames(env.turn(seeded.session_id, "answer", rev, _QUOTED, stream=True).text)

    assert frames[-1]["body"]["error_code"] == "tutor_unavailable"
    assert model.calls[-1]["purpose"] == f"tutor_{call}"
    assert "zebra-marker" not in caplog.text
    assert f"error=TutorUnavailableError kind={kind}" in caplog.text


def test_a_failure_without_a_model_call_says_where_it_happened(
    env: _Env, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    seeded = env.seed()

    async def commit_fails(*args: Any, **kwargs: Any) -> turn_store.FinishedTurn:
        raise RuntimeError(_QUOTED)

    monkeypatch.setattr(turn_store, "finish_turn", commit_fails)

    with caplog.at_level(logging.DEBUG):
        env.turn(seeded.session_id, "open", 0, stream=True)

    (record,) = [r for r in caplog.records if r.name == stream.__name__]
    assert "error=RuntimeError kind=none" in record.getMessage()
    assert re.search(r"test_stream\.py:\d+ commit_fails", record.getMessage())
    assert "zebra-marker" not in caplog.text
