"""Practice sources on a real student turn: the migrated schema, the turn on
``get_db_session`` as ``app_runtime`` with the student's claims (rules 5 and 11).
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

import database.session
import retrieval.hybrid_search as hybrid_search
from apollo.persistence.models import ProvisioningRun
from apollo.stages.guards import StageContext, load_stage_context
from apollo.stages.practice import citations
from apollo.stages.practice.state import PracticeState, StepSources
from apollo.stages.practice.tests import _builders, _seed
from apollo.stages.tests import factories
from database.models import EMBEDDING_DIM, Document, DocumentChunk
from tests.conftest import PGVECTOR_CONNECT_ARGS
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_VECTOR = [1.0] + [0.0] * (EMBEDDING_DIM - 1)


@pytest.fixture(autouse=True)
async def _app_database(migrated_stages_db: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """The app's own session factories, on the migrated database."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(hybrid_search, "embed_text", lambda _query: list(_VECTOR))
    monkeypatch.setattr(database.session, "_engines", {})
    monkeypatch.setattr(
        database.session,
        "_build_engine",
        lambda: create_async_engine(
            migrated_stages_db, poolclass=NullPool, connect_args=PGVECTOR_CONNECT_ARGS
        ),
    )
    async with database.session.get_async_session() as db:
        # Supabase grants this; the migration chain does not.
        await db.execute(text("GRANT USAGE ON SCHEMA extensions TO app_runtime"))
        await db.commit()


@dataclass(frozen=True)
class _Practice:
    student: str
    context: StageContext


async def _practice() -> _Practice:
    """A course in week 3 and a student's opened practice attempt in it."""
    student = str(uuid.uuid4())
    async with database.session.get_async_session() as db:
        course = await factories.make_course(db)
        course.current_week = 3
        await _stages_runtime_db.add_user(db, student, int(course.id), "student")
        seeded = await _seed.seed(db, user_id=student, course_id=int(course.id), opened=True)
        return _Practice(student, await load_stage_context(db, session_id=seeded.session_id))


async def _textbook(course_id: int, title: str) -> tuple[int, int]:
    """(document id, chunk id) of an unweeked document with one chunk."""
    async with database.session.get_async_session() as db:
        document = Document(
            title=title,
            material_kind="textbook",
            content=title,
            content_hash=uuid.uuid4().hex,
            course_id=course_id,
        )
        db.add(document)
        await db.flush()
        chunk = DocumentChunk(
            course_id=course_id,
            document_id=document.id,
            content="Continuity: water speeds up where the pipe narrows.",
            embedding=_VECTOR,
            page_number=2,
        )
        db.add(chunk)
        await db.commit()
        return int(document.id), int(chunk.id)


async def _register_solution(course_id: int, document_id: int) -> None:
    async with database.session.get_async_session() as db:
        db.add(
            ProvisioningRun.authored_set(
                search_space_id=course_id,
                set_index=0,
                solution_document_id=document_id,
                status="done",
            )
        )
        await db.commit()


@asynccontextmanager
async def _turn_session(student: str) -> AsyncIterator[AsyncSession]:
    """The session a practice route runs its turn on."""
    token = database.session.current_request_user_id.set(student)
    try:
        async with asynccontextmanager(database.session.get_db_session)() as db:
            assert await db.scalar(text("SELECT current_user")) == "app_runtime"
            await db.rollback()
            yield db
    finally:
        database.session.current_request_user_id.reset(token)


def _state(sources: StepSources | None = None) -> PracticeState:
    state = _builders.opened(_builders.fluid()).state
    state.steps[0] = state.steps[0].model_copy(update={"sources": sources})
    return state


async def _find(practice: _Practice) -> StepSources:
    async with _turn_session(practice.student) as db:
        return await citations.find_step_sources(
            db, context=practice.context, script=_builders.fluid(), step_index=0, state=_state()
        )


async def _reload(practice: _Practice, *chunk_ids: int) -> tuple[list[str], list[str]]:
    """(the markers offered, the chip labels) for a state holding these chunk ids."""
    async with _turn_session(practice.student) as db:
        bundle = await citations.reload_step_sources(
            db,
            context=practice.context,
            script=_builders.fluid(),
            step_index=0,
            state=_state(StepSources(chunk_ids=list(chunk_ids))),
        )
    offered = list(bundle.by_id())
    reply = " ".join(f"[{source}]" for source in offered)
    _, chips = citations.render_sources(reply, offered, bundle)
    markers = [snippet.citation_marker for snippet in bundle.snippets]
    return markers, [chip["label"] for chip in chips]


async def test_registered_solution_document_is_never_a_source_for_a_student() -> None:
    practice = await _practice()
    _, text_chunk = await _textbook(practice.context.course_id, "Course text")
    solution, solution_chunk = await _textbook(practice.context.course_id, "Homework key")
    await _register_solution(practice.context.course_id, solution)

    found = await _find(practice)

    assert found == StepSources(chunk_ids=[text_chunk], markers=["[Course text, p. 2]"])
    assert await _reload(practice, solution_chunk, text_chunk) == (
        ["[Course text, p. 2]"],
        ["[Course text, p. 2]"],
    )
