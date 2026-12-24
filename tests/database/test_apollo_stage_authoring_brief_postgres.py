"""What the problem writer is told about a concept, read from real Postgres rows."""

from __future__ import annotations

import logging

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Concept, Problem
from apollo.provisioning.problem_hash import problem_dup_hash
from apollo.schemas.problem import Problem as ProblemSchema
from apollo.stages.authoring.writer import load_brief
from apollo.stages.tests import factories
from apollo.subjects.curriculum_db import ConceptNotFoundError
from database.models import Course

pytestmark = pytest.mark.integration


async def _world(db: AsyncSession) -> tuple[Course, Concept]:
    course = await factories.make_course(db)
    return course, await factories.make_concept(db, int(course.id))


async def _add(
    db: AsyncSession,
    concept: Concept,
    code: str,
    difficulty: str = "intro",
    *,
    machine_written: bool = False,
    quarantined: bool = False,
) -> Problem:
    row = await factories.make_problem(db, concept, code, difficulty, quarantined=quarantined)
    changes: dict[str, object] = {"problem_text": f"Problem {code}."}
    if machine_written:
        changes["solution_source"] = "generated"
        changes["provenance"] = {"source": "generated", "writer": "apollo_stages"}
    for name, value in changes.items():
        setattr(row, name, value)
    await db.flush()
    return row


async def test_brief_lists_pulled_problems_as_existing_but_never_as_examples(
    db_session: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    """A pulled problem must not be written again, and must not be copied."""
    course, concept = await _world(db_session)
    live = await _add(db_session, concept, "p01")
    await _add(db_session, concept, "p02", quarantined=True)
    broken = await _add(db_session, concept, "p03")
    broken.reference_solution = {"steps": []}  # type: ignore[assignment]
    inventory = await _add(db_session, concept, "p04")
    inventory.tier = 1  # type: ignore[assignment]
    await db_session.flush()

    with caplog.at_level(logging.WARNING, logger="apollo.stages.authoring.writer"):
        brief = await load_brief(
            db_session, course_id=int(course.id), concept_id=int(concept.id), difficulty="intro"
        )

    assert [existing.problem_text for existing in brief.existing] == [
        "Problem p01.",
        "Problem p02.",
        "Problem p03.",
    ]
    assert [example["id"] for example in brief.examples] == ["p01"]
    assert "p03" in caplog.text
    schema = ProblemSchema.model_validate(live.to_pydantic_payload(concept_slug=str(concept.slug)))
    assert brief.existing[0].problem_dup_hash == problem_dup_hash(schema)


async def test_brief_prefers_hand_written_examples_of_the_same_difficulty(
    db_session: AsyncSession,
) -> None:
    course, concept = await _world(db_session)
    await _add(db_session, concept, "machine_hard", "hard", machine_written=True)
    await _add(db_session, concept, "hand_intro", "intro")
    await _add(db_session, concept, "hand_hard_1", "hard")
    await _add(db_session, concept, "hand_hard_2", "hard")

    brief = await load_brief(
        db_session, course_id=int(course.id), concept_id=int(concept.id), difficulty="hard"
    )

    assert [example["id"] for example in brief.examples] == [
        "hand_hard_1",
        "hand_hard_2",
        "hand_intro",
    ]
    assert (brief.course_name, brief.concept_slug) == (course.name, concept.slug)
    assert brief.canonical_symbols == tuple(concept.canonical_symbols)
    assert brief.normalization_map == concept.normalization_map


async def test_brief_refuses_another_courses_concept(db_session: AsyncSession) -> None:
    _, concept = await _world(db_session)
    other = await factories.make_course(db_session)

    with pytest.raises(ConceptNotFoundError):
        await load_brief(
            db_session, course_id=int(other.id), concept_id=int(concept.id), difficulty="intro"
        )
