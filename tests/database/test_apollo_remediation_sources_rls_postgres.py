"""Review pointers for a session with no grounding bundle, asked for on a real
student turn: the migrated schema, ``get_db_session`` as ``app_runtime``.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.overseer import remediation
from apollo.overseer.topic_score import TopicCredit, TopicScoreResult
from database.models import Document
from tests.database import test_apollo_practice_citations_rls_postgres as practice_rls

pytestmark = pytest.mark.integration

migrated_stages_db = practice_rls.migrated_stages_db
_app_database = practice_rls._app_database

_TOPIC = TopicCredit(
    canonical_key="continuity",
    display_name="Continuity",
    credit=0.0,
    status="missing",
    weight=1.0,
    misconceptions=(),
)
_FEEDBACK = {
    "headline": "Keep building.",
    "topic_feedback": [{"canonical_key": "continuity", "note": "Review it.", "quote": None}],
    "recap": [],
    "next_step": "Try again.",
}


async def _reviewed(
    practice: practice_rls._Practice, grounding_bundle: dict[str, Any] | None = None
) -> list[str]:
    """The labels of the pointers served for one weak topic."""
    async with practice_rls._turn_session(practice.student):
        decorated = await remediation.add_remediation_reviews(
            search_space_id=practice.context.course_id,
            topic_score=TopicScoreResult(10, "F", 0.1, 0.0, (_TOPIC,)),
            feedback=_FEEDBACK,
            grounding_bundle=grounding_bundle,
        )
    if decorated is None:
        return []
    return sorted(pointer["label"] for pointer in decorated["topic_feedback"][0]["review"])


async def test_a_registered_solution_document_is_never_a_pointer() -> None:
    practice = await practice_rls._practice()
    course_id = practice.context.course_id
    await practice_rls._textbook(course_id, "Course text")
    solution, _ = await practice_rls._textbook(course_id, "Homework key")
    await practice_rls._register_solution(course_id, solution)

    assert await _reviewed(practice) == ["[Course text, p. 2]"]


async def test_a_registered_solution_document_in_the_stored_bundle_is_never_a_pointer() -> None:
    practice = await practice_rls._practice()
    course_id = practice.context.course_id
    text_id, _ = await practice_rls._textbook(course_id, "Course text")
    solution, _ = await practice_rls._textbook(course_id, "Homework key")
    await practice_rls._register_solution(course_id, solution)
    snippets = [
        {"id": str(number), "citation_marker": marker, "metadata": {"document_id": document}}
        for number, (document, marker) in enumerate(
            [(text_id, "[Course text, p. 2]"), (solution, "[Homework key, p. 2]")]
        )
    ]

    assert await _reviewed(practice, {"snippets": snippets}) == ["[Course text, p. 2]"]


async def test_released_weekly_notes_are_found_and_an_unreleased_week_is_not() -> None:
    practice = await practice_rls._practice()
    await practice_rls._weekly_notes(practice.context.course_id, "Week two", 2)
    await practice_rls._weekly_notes(practice.context.course_id, "Week nine", 9)

    assert await _reviewed(practice) == ["[Week two, p. 2]"]


async def test_nothing_from_another_course_is_read() -> None:
    """The lookup session has no row security, so the course filter is all there is."""
    practice, other = await practice_rls._practice(), await practice_rls._practice()
    await practice_rls._textbook(practice.context.course_id, "Course text")
    await practice_rls._textbook(other.context.course_id, "Other text")
    await practice_rls._weekly_notes(other.context.course_id, "Other week", 2)

    assert await _reviewed(practice) == ["[Course text, p. 2]"]


def _track_lookups(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    events: list[str] = []
    real = remediation.read_only_session

    @asynccontextmanager
    async def tracked() -> AsyncIterator[AsyncSession]:
        events.append("opened")
        try:
            async with real() as db:
                yield db
        finally:
            events.append("closed")

    monkeypatch.setattr(remediation, "read_only_session", tracked)
    return events


async def test_the_lookup_session_is_closed_when_the_pointers_are_returned(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    practice = await practice_rls._practice()
    await practice_rls._textbook(practice.context.course_id, "Course text")
    events = _track_lookups(monkeypatch)

    assert await _reviewed(practice)

    assert events == ["opened", "closed"]


async def test_the_lookup_session_refuses_writes_and_is_closed_on_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    practice = await practice_rls._practice()
    document, _ = await practice_rls._textbook(practice.context.course_id, "Course text")
    events = _track_lookups(monkeypatch)

    async def writes(**kwargs: Any) -> None:
        await kwargs["db_session"].execute(
            update(Document).where(Document.id == document).values(title="changed")
        )

    monkeypatch.setattr(remediation, "retrieve_for_question", writes)

    with pytest.raises(Exception, match="read-only transaction"):
        await _reviewed(practice)

    assert events == ["opened", "closed"]
