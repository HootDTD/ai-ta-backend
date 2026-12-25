"""Real-PG regression tests for ``app.chat_messages.tool_inputs`` NULL handling.

Deployed databases carry ``chat_messages__tool_inputs__object_check`` (from
``supabase/migrations/20260717035041_create_app_schema_v1.sql``): the column must
be SQL NULL or a JSON object. ``append_turn`` assigns ``tool_inputs=None`` on
every plain chat turn, and a default ``JSONB`` column sends that as the JSON
literal ``'null'`` — which the constraint rejects, failing ``/ask`` with
"Failed to persist chat turn".

The ``db_session`` schema comes from ``Base.metadata.create_all`` and does not
carry that constraint, so these tests evaluate the constraint's own predicate
against the stored row. All real PG — no mocks.
"""

import pytest
from sqlalchemy import text

from chats.service import append_turn
from database.models import ChatMessage, ChatSession, Course

pytestmark = pytest.mark.integration

_USER = "00000000-0000-0000-0000-0000000000ac"

# Verbatim predicate of chat_messages__tool_inputs__object_check.
_CONSTRAINT_PREDICATE = "tool_inputs IS NULL OR jsonb_typeof(tool_inputs) = 'object'"


async def _seed_session(db_session) -> ChatSession:
    course = Course(
        name="tool inputs null space",
        slug=f"tool-inputs-null-{id(db_session)}",
        subject_name="Physics",
    )
    db_session.add(course)
    await db_session.flush()
    session = ChatSession(
        external_id=f"tool-inputs-chat-{id(db_session)}",
        user_id=_USER,
        course_id=course.id,
        metadata_={},
        memory_summary="",
    )
    db_session.add(session)
    await db_session.flush()
    return session


async def _stored_state(db_session, turn_id: int) -> tuple[bool, bool]:
    """Return (is SQL NULL, satisfies the deployed check constraint)."""
    row = (
        await db_session.execute(
            text(
                "SELECT tool_inputs IS NULL, "
                f"COALESCE({_CONSTRAINT_PREDICATE}, false) "
                "FROM app.chat_messages WHERE id = :id"
            ),
            {"id": turn_id},
        )
    ).one()
    return bool(row[0]), bool(row[1])


async def test_append_turn_without_tool_inputs_stores_sql_null(db_session):
    """The /ask user-turn shape: no tool inputs at all."""
    session = await _seed_session(db_session)
    turn = await append_turn(
        db_session,
        chat_session_id=session.id,
        user_id=_USER,
        course_id=session.course_id,
        role="user",
        content="what is fanno flow",
    )
    await db_session.commit()

    is_sql_null, satisfies_constraint = await _stored_state(db_session, turn.id)
    assert is_sql_null, "tool_inputs=None was stored as JSON 'null', not SQL NULL"
    assert satisfies_constraint


async def test_explicit_none_on_model_stores_sql_null(db_session):
    session = await _seed_session(db_session)
    turn = ChatMessage(
        course_id=session.course_id,
        chat_session_id=session.id,
        turn_index=1,
        external_id="1",
        role="assistant",
        content="x",
        tool_inputs=None,
    )
    db_session.add(turn)
    await db_session.commit()

    is_sql_null, satisfies_constraint = await _stored_state(db_session, turn.id)
    assert is_sql_null
    assert satisfies_constraint


async def test_tool_inputs_object_still_round_trips(db_session):
    session = await _seed_session(db_session)
    inputs = {"query": "isentropic flow", "top_k": 5}
    turn = await append_turn(
        db_session,
        chat_session_id=session.id,
        user_id=_USER,
        course_id=session.course_id,
        role="assistant",
        content="x",
        tool_name="search",
        tool_inputs=inputs,
    )
    await db_session.commit()

    is_sql_null, satisfies_constraint = await _stored_state(db_session, turn.id)
    assert not is_sql_null
    assert satisfies_constraint
    await db_session.refresh(turn)
    assert turn.tool_inputs == inputs
