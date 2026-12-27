"""How ``/ask/stream`` stores a work turn and remembers it, on real Postgres."""

from __future__ import annotations

import json
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select, text

import server
from chats.service import build_memory_context, list_recent_turns
from database.models import ChatMessage, ChatMessageWork, ChatSession, Course
from inputs.work.context import earlier_reading
from inputs.work.fuse import fuse
from inputs.work.reading import Reading
from inputs.work.schema import WorkIn
from inputs.work.turn import WorkTurn
from tests.database import _stages_runtime_db
from tests.inputs.contract import load_fixture
from tests.inputs.model_client import READING

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

STUDENT = "00000000-0000-0000-0000-0000000000c1"
WORK = load_fixture("ask.work-turn.json")["work"]


class Chat:
    def __init__(self, db_session: Any, course_id: int) -> None:
        self.db_session = db_session
        self.turn = {
            "auth": SimpleNamespace(user_id=STUDENT),
            "chat_id": "chat-1a2b3c4d",
            "search_space_id": course_id,
            "attachments": [],
            "meta": {"class_name": "Fluids"},
        }

    async def typed(self, content: str) -> str:
        return await server._load_memory_and_append_user_turn_async(
            user_content=content, **self.turn
        )

    async def work(self, content: str, work: dict[str, Any] = WORK) -> tuple[str, bool]:
        parsed = WorkIn.model_validate(work)
        turn = WorkTurn(content, parsed, [], fuse(parsed), Reading.model_validate(READING))
        return await server._load_memory_and_append_work_turn_async(
            work_turn=turn, user_content=content, **self.turn
        )

    async def plain_memory(self) -> str:
        """The memory of the chat as it was built before work turns existed."""
        session = await self.db_session.scalar(select(ChatSession))
        turns = await list_recent_turns(
            self.db_session,
            chat_session_id=session.id,
            user_id=STUDENT,
            course_id=session.course_id,
        )
        return build_memory_context(session.memory_summary or "", turns)


async def open_chat(db_session: Any, monkeypatch: pytest.MonkeyPatch) -> Chat:
    @asynccontextmanager
    async def session():
        yield db_session

    monkeypatch.setattr(server, "get_async_session", session)
    monkeypatch.setattr(db_session, "commit", db_session.flush)
    course = Course(name="Work", slug="work-turn", subject_name="Fluids")
    db_session.add(course)
    await db_session.flush()
    return Chat(db_session, course.id)


@pytest.fixture
async def chat(db_session, monkeypatch: pytest.MonkeyPatch) -> Chat:
    return await open_chat(db_session, monkeypatch)


async def test_a_work_turn_is_stored_with_what_was_read(db_session, chat: Chat) -> None:
    assert await chat.work("Is this right?") == ("", True)
    message = await db_session.scalar(select(ChatMessage))
    stored = await db_session.scalar(select(ChatMessageWork))
    assert (message.role, message.content) == ("user", "Is this right?")
    assert stored.message_id == message.id
    assert stored.reading == Reading.model_validate(READING).interpretation()


async def test_the_next_turn_remembers_the_reading(chat: Chat) -> None:
    await chat.work("Is this right?")
    plain = await chat.plain_memory()
    conversation, note = (await chat.typed("Why?")).rsplit("\n\n", 1)
    assert conversation == plain
    assert note.startswith(earlier_reading({}).removesuffix("{}"))
    reading = json.loads(note[note.index("{") :])
    assert reading == Reading.model_validate(READING).interpretation()

    plain = await chat.plain_memory()
    assert await chat.typed("And now?") == plain


async def test_a_chat_without_work_builds_the_same_memory_as_before(chat: Chat) -> None:
    assert await chat.typed("What is a nozzle?") == ""
    plain = await chat.plain_memory()
    assert plain == "Recent conversation turns:\nUser: What is a nozzle?"
    assert await chat.typed("Why?") == plain


async def test_work_the_database_refuses_leaves_the_chat_turn_stored(
    db_session, chat: Chat, caplog: pytest.LogCaptureFixture
) -> None:
    speech = [{"id": "s1", "t0": 0, "t1": 1, "text": "zebra\x00quartz"}]
    assert await chat.work("Is this right?", {**WORK, "speech": speech}) == ("", False)
    assert await db_session.scalar(select(ChatMessage.content)) == "Is this right?"
    assert await db_session.scalar(select(ChatMessageWork)) is None
    assert "Storing the work failed: error=DataError" in caplog.text
    assert "zebra" not in caplog.text
    assert await chat.typed("Why?") == "Recent conversation turns:\nUser: Is this right?"


async def test_without_the_table_turns_are_still_stored_and_remembered(
    db_session, chat: Chat
) -> None:
    await db_session.execute(text("DROP TABLE app.chat_message_work"))
    assert await chat.work("Is this right?") == ("", False)
    assert await chat.typed("Why?") == "Recent conversation turns:\nUser: Is this right?"


async def test_the_constraints_of_the_migrated_schema_accept_a_chat_turn(
    migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db_session:
        chat = await open_chat(db_session, monkeypatch)
        await _stages_runtime_db.add_user(
            db_session, STUDENT, chat.turn["search_space_id"], "student"
        )
        assert await chat.typed("What is a nozzle?") == ""
        assert await chat.typed("Why?") == "Recent conversation turns:\nUser: What is a nozzle?"
