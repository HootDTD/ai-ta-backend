"""Practice citations on real Postgres: week gating by chunk id, and a timed-out lookup."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.persistence.stage_models  # noqa: F401 - registers the tables before create_all
import database.session
import retrieval.hybrid_search as hybrid_search
from apollo.stages.guards import StageContext, load_stage_context
from apollo.stages.practice import citations
from apollo.stages.practice.state import StepSources
from apollo.stages.practice.tests import _builders, _seed
from database.models import EMBEDDING_DIM, Course, Document, DocumentChunk, Upload

pytestmark = pytest.mark.integration

_VECTOR = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


@pytest.fixture(autouse=True)
def _environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(hybrid_search, "embed_text", lambda _query: list(_VECTOR))


async def _practice(db: AsyncSession, slug: str) -> StageContext:
    course = Course(name="Citations", slug=slug, subject_name="Fluids", current_week=3)
    db.add(course)
    await db.flush()
    seeded = await _seed.seed(db, user_id=str(uuid.uuid4()), course_id=int(course.id), opened=True)
    return await load_stage_context(db, session_id=seeded.session_id)


async def _weekly_notes(db: AsyncSession, course_id: int, title: str, week: int) -> int:
    """An uploaded notes document with one chunk; returns the chunk id."""
    document = Document(
        title=title,
        material_kind="notes",
        content=title,
        content_hash=uuid.uuid4().hex,
        week=week,
        course_id=course_id,
    )
    db.add(document)
    await db.flush()
    db.add(
        Upload(
            course_id=course_id,
            document_id=document.id,
            week=week,
            kind="notes",
            title=title,
            status="ready",
            is_latest=True,
        )
    )
    chunk = DocumentChunk(
        course_id=course_id,
        document_id=document.id,
        content="Continuity: water speeds up where the pipe narrows.",
        embedding=_VECTOR,
        page_number=2,
    )
    db.add(chunk)
    await db.flush()
    return int(chunk.id)


async def test_unreleased_week_never_cited(
    pg_committing_sessions: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    maker, slug_prefix = pg_committing_sessions
    monkeypatch.setattr(database.session, "get_async_session", maker)
    async with maker() as db_session:
        context = await _practice(db_session, f"{slug_prefix}-week")
        chunk_id = await _weekly_notes(db_session, context.course_id, "Week two", 2)
        await db_session.commit()
        await _assert_cited_until_the_week_moves(db_session, context, chunk_id)


async def _assert_cited_until_the_week_moves(
    db_session: AsyncSession, context: StageContext, chunk_id: int
) -> None:
    script = _builders.fluid()
    state = _builders.opened(script).state
    lookup: dict[str, Any] = {"context": context, "script": script, "step_index": 0}

    found = await citations.find_step_sources(db_session, state=state, **lookup)

    assert found == StepSources(chunk_ids=[chunk_id], markers=["[Week two, p. 2]"])
    state.steps[0] = state.steps[0].model_copy(update={"sources": found})
    bundle = await citations.reload_step_sources(db_session, state=state, **lookup)
    assert [snippet.citation_marker for snippet in bundle.snippets] == found.markers

    for model in (Document, Upload):
        await db_session.execute(
            update(model).where(model.course_id == context.course_id).values(week=9)
        )
    await db_session.commit()

    moved = await citations.reload_step_sources(db_session, state=state, **lookup)
    assert moved.snippets == ()
    assert await citations.find_step_sources(db_session, state=state, **lookup) == StepSources()


async def test_session_is_usable_after_a_retrieval_timeout(
    pg_committing_sessions: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    maker, slug_prefix = pg_committing_sessions
    async with maker() as db:
        context = await _practice(db, f"{slug_prefix}-cite")
    script = _builders.fluid()

    async def stuck(**kwargs: Any) -> None:
        await kwargs["db_session"].execute(text("SELECT pg_sleep(30)"))

    monkeypatch.setattr(database.session, "get_async_session", maker)
    monkeypatch.setattr(citations, "retrieve_for_question", stuck)
    monkeypatch.setattr(citations, "_LOOKUP_TIMEOUT_S", 0.5)

    async with maker() as db:
        found = await citations.find_step_sources(
            db,
            context=context,
            script=script,
            step_index=0,
            state=_builders.opened(script).state,
        )

        assert found.chunk_ids == []
        assert await db.scalar(text("SELECT 1")) == 1
        await db.commit()
