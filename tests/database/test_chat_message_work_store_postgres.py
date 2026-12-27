"""``inputs/work/store.py`` and the two /chats reads that use it, on real Postgres."""

from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import event, func, inspect, select, text
from sqlalchemy.exc import DBAPIError

import chats.routes
from chats.service import append_turn, delete_chat_session_for_user, serialize_chat_session
from database.models import ChatMessage, ChatMessageWork, ChatSession, Course
from inputs.work.schema import WorkIn
from inputs.work.store import latest_reading, save_work, sketch_png, work_for_chat
from tests.inputs.contract import load_fixture

pytestmark = pytest.mark.integration

OWNER = "00000000-0000-0000-0000-0000000000c1"
OTHER = "00000000-0000-0000-0000-0000000000c2"
CHAT = "chat-1a2b3c4d"
WORK = load_fixture("ask.work-turn.json")["work"]
PNG = base64.b64decode(WORK["sketch"]["data_url"].split(",", 1)[1])
READING = {k: v for k, v in load_fixture("event.interpretation.json").items() if k != "saved"}


@pytest.fixture
async def chat(db_session) -> ChatSession:
    course = Course(name="Work", slug="chat-message-work", subject_name="Fluids")
    db_session.add(course)
    await db_session.flush()
    session = ChatSession(external_id=CHAT, user_id=OWNER, course_id=course.id, metadata_={})
    db_session.add(session)
    await db_session.flush()
    return session


async def _turn(
    db_session, chat: ChatSession, role: str = "user", work: dict[str, Any] | None = None, **values
) -> ChatMessage:
    message = await append_turn(
        db_session,
        chat_session_id=chat.id,
        user_id=OWNER,
        course_id=chat.course_id,
        role=role,
        **({"content": "words"} | values),
    )
    await db_session.flush()
    if work:
        await save_work(db_session, message=message, work=WorkIn(**work), reading=READING)
    return message


def _scope(chat: ChatSession, **overrides) -> dict[str, Any]:
    return {
        "chat_session_id": chat.id,
        "user_id": OWNER,
        "course_id": chat.course_id,
    } | overrides


@asynccontextmanager
async def _statements(db_session):
    seen: list[str] = []
    engine = db_session.bind.engine.sync_engine

    def record(_conn, _cursor, statement, *_):
        seen.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


async def _get(db_session, monkeypatch, path: str, user_id: str = OWNER):
    """GET on the real router, its queries run on ``db_session``."""
    loop = asyncio.get_running_loop()

    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(chats.routes, "get_async_session", session)
    monkeypatch.setattr(
        chats.routes,
        "run_async",
        lambda coro: asyncio.run_coroutine_threadsafe(coro, loop).result(),
    )
    monkeypatch.setattr(
        chats.routes, "resolve_auth_context", lambda _request: SimpleNamespace(user_id=user_id)
    )
    app = FastAPI()
    app.include_router(chats.routes.router)
    return await asyncio.to_thread(TestClient(app).get, path)


async def test_a_chat_serializes_to_the_shape_the_client_expects(db_session, chat):
    expected = load_fixture("chat.with-work.json")
    sent = [WORK, None, load_fixture("ask.sketch-only.json")["work"], None]
    for turn, work in zip(expected["turns"], sent, strict=True):
        fields = ("role", "content", "created_at", "model", "attachments", "citations")
        await _turn(db_session, chat, work=work, **{name: turn[name] for name in fields})
    chat.metadata_ = expected["meta"]

    loaded = await serialize_chat_session(db_session, chat_id=CHAT, user_id=OWNER)

    for turns in (loaded["turns"], expected["turns"]):
        for turn in turns:
            del turn["turn_id"]
    assert json.loads(json.dumps(loaded)) == expected


async def test_speech_without_a_sketch_is_stored_without_one(db_session, chat):
    work = load_fixture("ask.speech-only.json")["work"]
    message = await _turn(db_session, chat, work=work)
    stored = (await work_for_chat(db_session, **_scope(chat)))[message.id]
    assert stored == {"speech": work["speech"], "ink": [], "sketch": None, "reading": READING}
    assert await sketch_png(db_session, chat_id=CHAT, turn_id="1", user_id=OWNER) is None


async def test_loading_a_chat_never_reads_the_image(db_session, chat):
    await _turn(db_session, chat, work=WORK)
    db_session.expunge_all()
    async with _statements(db_session) as seen:
        await serialize_chat_session(db_session, chat_id=CHAT, user_id=OWNER)
    assert any("chat_message_work" in statement for statement in seen)
    assert not any("sketch_png" in statement for statement in seen)
    row = await db_session.scalar(select(ChatMessageWork))
    assert "sketch_png" in inspect(row).unloaded


async def test_reads_are_limited_to_the_owner_and_the_course(db_session, chat):
    await _turn(db_session, chat, work=WORK)
    for wrong in ({"user_id": OTHER}, {"course_id": chat.course_id + 1}):
        assert await work_for_chat(db_session, **_scope(chat, **wrong)) == {}
        assert await latest_reading(db_session, **_scope(chat, **wrong)) is None


async def test_the_latest_reading_is_that_of_the_last_user_turn(db_session, chat):
    assert await latest_reading(db_session, **_scope(chat)) is None
    await _turn(db_session, chat, work=WORK)
    await _turn(db_session, chat, role="assistant")
    assert await latest_reading(db_session, **_scope(chat)) == READING
    await _turn(db_session, chat)
    assert await latest_reading(db_session, **_scope(chat)) is None


async def test_the_sketch_is_served_to_its_owner_only(db_session, chat, monkeypatch):
    await _turn(db_session, chat, work=WORK)
    await _turn(db_session, chat, role="assistant")
    path = f"/chats/{CHAT}/turns/1/sketch"

    response = await _get(db_session, monkeypatch, path)
    assert (response.status_code, response.headers["content-type"]) == (200, "image/png")
    assert response.content == PNG

    assert (await _get(db_session, monkeypatch, path, OTHER)).status_code == 404
    for missing in (f"/chats/{CHAT}/turns/2/sketch", "/chats/another/turns/1/sketch"):
        assert (await _get(db_session, monkeypatch, missing)).status_code == 404


async def test_deleting_a_chat_deletes_its_work(db_session, chat):
    await _turn(db_session, chat, work=WORK)
    assert await delete_chat_session_for_user(db_session, chat_id=CHAT, user_id=OWNER)
    assert await db_session.scalar(select(func.count()).select_from(ChatMessageWork)) == 0


async def test_without_the_table_a_chat_still_loads_and_has_no_work(
    db_session, chat, monkeypatch, caplog
):
    await _turn(db_session, chat, content="typed words")
    await db_session.execute(text("DROP TABLE app.chat_message_work"))

    response = await _get(db_session, monkeypatch, f"/chats/{CHAT}")
    assert response.status_code == 200
    (turn,) = response.json()["turns"]
    assert turn["content"] == "typed words"
    assert "work" not in turn
    assert await latest_reading(db_session, **_scope(chat)) is None
    sketch = await _get(db_session, monkeypatch, f"/chats/{CHAT}/turns/1/sketch")
    assert sketch.status_code == 404
    assert "chat_message_work is missing" in caplog.text
    assert "typed words" not in caplog.text


async def test_any_other_database_error_is_not_read_as_no_work(
    db_session, chat, monkeypatch, caplog
):
    await db_session.execute(text("ALTER TABLE app.chat_message_work RENAME sketch_png TO gone"))
    with pytest.raises(DBAPIError):
        await sketch_png(db_session, chat_id=CHAT, turn_id="1", user_id=OWNER)
    response = await _get(db_session, monkeypatch, f"/chats/{CHAT}/turns/1/sketch")
    assert (response.status_code, response.json()) == (500, {"detail": "failed to load sketch"})
    assert f"Failed to load a sketch of chat {CHAT}: ProgrammingError" in caplog.text
