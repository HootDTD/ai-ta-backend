"""A pasted NUL or unpaired surrogate is dropped from a teaching message.

Postgres stores neither, so the turn used to end in a server error.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select

from apollo.handlers import chat
from apollo.handlers.intent import IntentVerdict
from apollo.knowledge_graph.store import WriteEdgesResult
from apollo.ontology import KGGraph
from apollo.persistence.models import SessionPhase, TutoringMessage
from apollo.smart_questions import QuestionDecision
from tests.database.test_apollo_chat_claim_guard_postgres import _seed

pytestmark = pytest.mark.integration


@pytest.fixture
def heard(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The messages the models were given; everything but Postgres is faked."""
    said: list[str] = []
    store = MagicMock()
    store.read_graph = AsyncMock(return_value=KGGraph())
    store.write_nodes = AsyncMock(return_value=0)
    store.write_edges = AsyncMock(return_value=WriteEdgesResult(written=0))

    def classify(*, utterance: str, **_: Any) -> IntentVerdict:
        said.append(utterance)
        intent = "done" if utterance.startswith("done") else "teaching"
        return IntentVerdict(intent=intent, confidence=1.0, reason="")

    question = QuestionDecision(action="ask", question="tell me more", target_node_id=None)
    for name, fake in (
        ("KGStore", MagicMock(return_value=store)),
        ("parse_utterance", MagicMock(return_value=([], []))),
        ("plan_next_question", AsyncMock(return_value=question)),
        ("classify_intent", classify),
        ("_find_problem", AsyncMock(return_value=MagicMock(problem_text="find P2"))),
        ("load_concept_definition", AsyncMock(return_value=MagicMock())),
    ):
        monkeypatch.setattr(chat, name, fake)
    return said


@pytest.mark.parametrize(
    ("message", "stored"),
    [
        ("F = \x00ma", "F = ma"),
        ("F = \ud800ma", "F = ma"),
        ("done\x00", "done"),
        ("  F = ma,\r\n\tso a \u2248 2 m/s\u00b2 \U0001f600 ", None),
        ("\x00\udfff", ""),
    ],
    ids=["nul", "unpaired_surrogate", "confirmation_turn", "ordinary", "only_bad_characters"],
)
async def test_a_teaching_message_is_stored_without_what_postgres_cannot_hold(
    pg_committing_sessions: Any, heard: list[str], message: str, stored: str | None
) -> None:
    maker, slug_prefix = pg_committing_sessions
    session_id, attempt_id = await _seed(maker, slug_prefix, phase=SessionPhase.TEACHING.value)
    # An ordinary message is kept byte for byte.
    expected = message if stored is None else stored

    async with maker() as db:
        await chat.handle_chat(db=db, neo=None, session_id=session_id, message=message)

    async with maker() as db:
        contents = (
            await db.scalars(
                select(TutoringMessage.content).where(
                    TutoringMessage.attempt_id == attempt_id, TutoringMessage.role == "student"
                )
            )
        ).all()
    assert list(contents) == [expected]
    assert heard == [expected]
