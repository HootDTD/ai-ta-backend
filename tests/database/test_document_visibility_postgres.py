"""The week gate reads each document's own course, however many documents there are."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from database.models import Course, Document, Upload
from retrieval.document_visibility import active_document_conditions

pytestmark = pytest.mark.integration


async def _course(db: AsyncSession, current_week: int) -> int:
    course = Course(
        name="Weeks",
        slug=f"weeks-{uuid.uuid4().hex[:12]}",
        subject_name="Fluids",
        current_week=current_week,
    )
    db.add(course)
    await db.flush()
    return int(course.id)


async def _weekly(db: AsyncSession, course_id: int, kind: str, week: int) -> int:
    title = f"{kind} week {week}"
    document = Document(
        title=title,
        material_kind=kind,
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
            kind=kind,
            title=title,
            status="ready",
            is_latest=True,
        )
    )
    await db.flush()
    return int(document.id)


async def test_each_document_is_gated_by_its_own_courses_current_week(
    db_session: AsyncSession,
) -> None:
    early, late = await _course(db_session, 2), await _course(db_session, 5)
    visible: dict[int, set[int]] = {}
    for course_id, current_week in ((early, 2), (late, 5)):
        documents = {
            week: await _weekly(db_session, course_id, kind, week)
            for week, kind in ((1, "notes"), (2, "slides"), (4, "notes"), (6, "slides"))
        }
        visible[course_id] = {
            document for week, document in documents.items() if week <= current_week
        }

    for course_id, expected in visible.items():
        found = await db_session.scalars(
            select(Document.id).where(*active_document_conditions(course_id))
        )

        assert set(found) == expected
