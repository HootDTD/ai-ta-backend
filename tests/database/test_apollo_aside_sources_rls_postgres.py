"""Ask Hoot aside sources on a real student turn: the migrated schema, the turn on
``get_db_session`` as ``app_runtime`` with the student's claims. Model calls are stubbed.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

import ai.main_ai
import database.session
import retrieval.pipeline
from apollo.handlers import chat
from apollo.hoot_bridge.reference_answer import ReferenceAsideResult, answer_reference_question
from apollo.knowledge_graph.store import KGStore
from apollo.persistence.models import TutoringMessage, TutoringSession
from database.models import Document, DocumentChunk
from tests.database import test_apollo_practice_citations_rls_postgres as practice_rls

pytestmark = pytest.mark.integration

migrated_stages_db = practice_rls.migrated_stages_db
_app_database = practice_rls._app_database

_SOLUTION_TEXT = "Worked key: the outlet speed is 12 metres per second."


@pytest.fixture(autouse=True)
def writer(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Stub every model call. The writer repeats all it is given, with each marker."""

    def solve(_task: Any, bundle: Any, **_kwargs: Any) -> SimpleNamespace:
        said = " ".join(f"{sn.text} {sn.citation_marker}" for sn in bundle.snippets)
        return SimpleNamespace(final_text=said, final_answers={})

    solver = MagicMock(side_effect=solve)
    monkeypatch.setattr(
        ai.main_ai, "check_question_relevance", MagicMock(return_value={"relevance": "full"})
    )
    monkeypatch.setattr(ai.main_ai, "extract_and_filter_keywords", lambda *_a, **_k: ("", []))
    monkeypatch.setattr(ai.main_ai, "parse_question", MagicMock())
    monkeypatch.setattr(ai.main_ai, "solve_with_bundle", solver)
    return solver


def _problem(practice: practice_rls._Practice) -> Any:
    return SimpleNamespace(
        database_id=practice.context.problem_id,
        concept_id="continuity",
        problem_text="Water flows through a narrowing pipe.",
    )


async def _ask(practice: practice_rls._Practice, db: AsyncSession) -> ReferenceAsideResult:
    return await answer_reference_question(
        db=db,
        course_id=practice.context.course_id,
        question="What is continuity?",
        problem=_problem(practice),
    )


async def _aside(practice: practice_rls._Practice) -> ReferenceAsideResult:
    async with practice_rls._turn_session(practice.student) as db:
        return await _ask(practice, db)


def _offered(writer: MagicMock) -> list[str]:
    return sorted(sn.citation_marker for sn in writer.call_args.args[1].snippets)


def _labels(result: ReferenceAsideResult) -> list[str]:
    return sorted(chip["label"] for chip in result.citations)


async def _set_chunk_text(chunk_id: int, content: str) -> None:
    async with database.session.get_async_session() as db:
        await db.execute(
            update(DocumentChunk).where(DocumentChunk.id == chunk_id).values(content=content)
        )
        await db.commit()


async def test_registered_solution_document_never_reaches_the_writer_chips_or_reply(
    writer: MagicMock,
) -> None:
    practice = await practice_rls._practice()
    course_id = practice.context.course_id
    await practice_rls._textbook(course_id, "Course text")
    solution, chunk = await practice_rls._textbook(course_id, "Homework key")
    await _set_chunk_text(chunk, _SOLUTION_TEXT)
    await practice_rls._register_solution(course_id, solution)

    result = await _aside(practice)

    assert _offered(writer) == ["[Course text, p. 2]"]
    assert _labels(result) == ["[Course text, p. 2]"]
    assert _SOLUTION_TEXT not in result.text
    assert "[Homework key" not in result.text


async def test_released_weekly_notes_are_cited_and_an_unreleased_week_is_not(
    writer: MagicMock,
) -> None:
    practice = await practice_rls._practice()
    await practice_rls._weekly_notes(practice.context.course_id, "Week two", 2)
    await practice_rls._weekly_notes(practice.context.course_id, "Week nine", 9)

    result = await _aside(practice)

    assert _offered(writer) == ["[Week two, p. 2]"]
    assert _labels(result) == ["[Week two, p. 2]"]
    assert "[Week two, p. 2]" in result.text
    assert "Week nine" not in result.text


async def test_another_courses_material_never_comes_back(writer: MagicMock) -> None:
    """The lookup session has no row security, so the course filter is all there is."""
    practice, other = await practice_rls._practice(), await practice_rls._practice()
    await practice_rls._textbook(practice.context.course_id, "Course text")
    await practice_rls._textbook(other.context.course_id, "Other text")
    await practice_rls._weekly_notes(other.context.course_id, "Other week", 2)

    result = await _aside(practice)

    assert _offered(writer) == ["[Course text, p. 2]"]
    assert _labels(result) == ["[Course text, p. 2]"]


async def test_a_failed_lookup_raises_and_leaves_the_turns_transaction_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The failure here is a write, which the read-only lookup session refuses."""
    practice = await practice_rls._practice()
    document, _ = await practice_rls._textbook(practice.context.course_id, "Course text")

    async def writes(**kwargs: Any) -> None:
        await kwargs["db_session"].execute(
            update(Document).where(Document.id == document).values(title="changed")
        )
        await kwargs["db_session"].commit()

    monkeypatch.setattr(retrieval.pipeline, "retrieve_for_question", writes)
    async with practice_rls._turn_session(practice.student) as db:
        await db.execute(text("SELECT set_config('apollo.turn', 'kept', true)"))

        with pytest.raises(Exception, match="read-only transaction"):
            await _ask(practice, db)

        assert await db.scalar(text("SELECT current_setting('apollo.turn', true)")) == "kept"
    async with database.session.get_async_session() as db:
        assert (await db.get_one(Document, document)).title == "Course text"


async def test_a_lookup_session_that_cannot_open_gets_the_usual_apology(
    monkeypatch: pytest.MonkeyPatch, writer: MagicMock
) -> None:
    practice = await practice_rls._practice()
    monkeypatch.setattr(
        database.session,
        "read_only_session",
        MagicMock(side_effect=ConnectionError("pool exhausted")),
    )

    async with practice_rls._turn_session(practice.student) as db:
        sess = (
            await db.scalars(
                select(TutoringSession).where(TutoringSession.user_id == practice.student)
            )
        ).one()
        session_id = sess.id
        response = await chat._execute_reference_question(
            db=db,
            sess=sess,
            attempt_id=practice.context.attempt_id,
            message="What is continuity?",
            store=KGStore(db, None),
            problem=_problem(practice),
        )
        said = (
            await db.scalars(
                select(TutoringMessage.content)
                .where(TutoringMessage.session_id == session_id)
                .order_by(TutoringMessage.turn_index)
            )
        ).all()

    assert response["apollo_reply"] == chat._REFERENCE_QUESTION_APOLOGY
    assert said[-2:] == ["What is continuity?", chat._REFERENCE_QUESTION_APOLOGY]
    writer.assert_not_called()


async def test_the_guard_still_declines_before_any_lookup(
    monkeypatch: pytest.MonkeyPatch, writer: MagicMock
) -> None:
    practice = await practice_rls._practice()
    await practice_rls._textbook(practice.context.course_id, "Course text")
    guard = MagicMock(return_value={"relevance": "none"})
    lookup = AsyncMock()
    monkeypatch.setattr(ai.main_ai, "check_question_relevance", guard)
    monkeypatch.setattr(retrieval.pipeline, "retrieve_for_question", lookup)

    result = await _aside(practice)

    assert (result.in_scope, result.citations) == (False, [])
    guard.assert_called_once()
    lookup.assert_not_awaited()
    writer.assert_not_called()


async def test_the_lookup_session_is_closed_before_the_writer_runs(
    monkeypatch: pytest.MonkeyPatch, writer: MagicMock
) -> None:
    practice = await practice_rls._practice()
    await practice_rls._textbook(practice.context.course_id, "Course text")
    events: list[str] = []
    real = database.session.read_only_session

    @asynccontextmanager
    async def tracked() -> AsyncIterator[AsyncSession]:
        async with real() as db:
            yield db
        events.append("closed")

    solve = writer.side_effect

    def solves(*args: Any, **kwargs: Any) -> SimpleNamespace:
        events.append("writer")
        return solve(*args, **kwargs)

    writer.side_effect = solves
    monkeypatch.setattr(database.session, "read_only_session", tracked)

    await _aside(practice)

    assert events == ["closed", "writer"]
