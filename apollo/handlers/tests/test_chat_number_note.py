"""The two chat turns that end in a graded report carry the wrong-number note."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent import structured_llm
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.handlers import chat, done
from apollo.handlers.intent import IntentVerdict
from apollo.knowledge_graph.store import WriteEdgesResult
from apollo.ontology import KGGraph
from apollo.persistence.models import ProblemAttempt, TutoringSession
from apollo.smart_questions import QuestionDecision
from apollo.stages import number_note
from apollo.stages.tests import factories
from apollo.stages.tests.test_number_note_routes import (
    _ANSWER,
    _NOTE,
    _Reader,
    _script_json,
)


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> _Reader:
    fake = _Reader()
    monkeypatch.setattr(structured_llm, "call_structured", fake)
    return fake


@dataclass(frozen=True)
class _Turn:
    session: TutoringSession
    session_id: int
    attempt_id: int
    message: str


async def _seed(db: AsyncSession, *, confirmed: bool) -> _Turn:
    """A teaching turn that will end in Done: ``yes`` to the gate, or auto-done."""
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept)
    row = await factories.make_usable_script(db, problem)
    row.script = _script_json()  # type: ignore[assignment]  # untyped column
    session = await factories.make_session(
        db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_message(db, session, content=_ANSWER, attempt_id=int(attempt.id))
    session.pending_intent = "done" if confirmed else None  # type: ignore[assignment]
    await db.commit()
    return _Turn(session, int(session.id), int(attempt.id), "yes" if confirmed else "that is all")


@contextmanager
def _turn_patches(done_result: dict[str, Any]) -> Iterator[None]:
    """Everything a turn reaches that is a model or Neo4j; the planner says done."""
    store = MagicMock()
    store.read_graph = AsyncMock(return_value=KGGraph())
    store.write_nodes = AsyncMock(return_value=0)
    store.write_edges = AsyncMock(return_value=WriteEdgesResult(written=0))
    replaced: dict[str, Any] = {
        "KGStore": MagicMock(return_value=store),
        "parse_utterance": MagicMock(return_value=([], [])),
        "plan_next_question": AsyncMock(return_value=QuestionDecision(action="done")),
        "classify_intent": MagicMock(
            return_value=IntentVerdict(intent="teaching", confidence=1.0, reason="")
        ),
        "_find_problem": AsyncMock(return_value=MagicMock(problem_text="find P2")),
        "load_concept_definition": AsyncMock(return_value=MagicMock()),
        "_graded_topic_counts": MagicMock(return_value=(0, 0)),
    }
    with (
        patch.multiple(chat, **replaced),
        patch.object(done, "handle_done", AsyncMock(return_value=done_result)),
    ):
        yield


async def _say(db: AsyncSession, turn: _Turn, done_result: dict[str, Any]) -> dict[str, Any]:
    with _turn_patches(done_result):
        out = await chat.handle_chat(
            db=db, neo=None, session_id=turn.session_id, message=turn.message
        )
    result: dict[str, Any] = out["intent_executed"]["result"]
    return result


def _grade() -> dict[str, Any]:
    return {"xp_earned": 5, "transcript": [{"role": "student", "content": _ANSWER}]}


@pytest.mark.parametrize("confirmed", [True, False], ids=["confirmed-done", "auto-done"])
async def test_both_chat_done_paths_carry_the_note(
    db: AsyncSession, reader: _Reader, monkeypatch: pytest.MonkeyPatch, confirmed: bool
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_REASONING_GRADING_COURSE_IDS", str(TEST_SPACE_ID))
    turn = await _seed(db, confirmed=confirmed)

    result = await _say(db, turn, _grade())

    assert result == {**_grade(), number_note.NOTE_KEY: _NOTE}
    stored = await db.scalar(
        select(ProblemAttempt.diagnostic_report).where(ProblemAttempt.id == turn.attempt_id)
    )
    assert stored == {number_note.NOTE_KEY: _NOTE}


@pytest.mark.parametrize("confirmed", [True, False], ids=["confirmed-done", "auto-done"])
async def test_chat_done_result_is_unchanged_with_the_latch_off(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, confirmed: bool
) -> None:
    """The latch is checked where chat.py was edited, not only inside the helper."""
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY", raising=False)
    monkeypatch.setenv("APOLLO_REASONING_GRADING_COURSE_IDS", str(TEST_SPACE_ID))
    helper = AsyncMock(side_effect=AssertionError("the note was asked for with the latch off"))
    monkeypatch.setattr(number_note, "with_number_note", helper)
    turn = await _seed(db, confirmed=confirmed)
    grade = _grade()

    result = await _say(db, turn, grade)

    assert result is grade
    helper.assert_not_awaited()
