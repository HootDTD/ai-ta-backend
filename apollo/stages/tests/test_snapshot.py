"""The stage-aware session snapshot (contracts 5.5, P7), read through ``handle_get_session``."""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID, TEST_USER_ID_2
from apollo.handlers import lifecycle
from apollo.ontology import KGGraph
from apollo.persistence.models import Problem, ProblemAttempt, TutoringSession
from apollo.stages.exam import snapshot as exam_snapshot
from apollo.stages.practice import snapshot as practice_snapshot
from apollo.stages.tests import factories
from database.models import ChatSession

_PUBLIC_PROBLEM_KEYS = {
    "id",
    "concept_id",
    "difficulty",
    "problem_text",
    "given_values",
    "target_unknown",
}


@pytest.fixture(autouse=True)
def _course_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    monkeypatch.setenv("INTERACTION4", "true")
    monkeypatch.setenv("INTERACTION_CONCEPTS", "")
    store = MagicMock()
    store.read_graph = AsyncMock(return_value=KGGraph())
    monkeypatch.setattr(lifecycle, "KGStore", MagicMock(return_value=store))


@dataclass
class _Builders:
    practice: AsyncMock
    exam: AsyncMock


@pytest.fixture(autouse=True)
def builders(monkeypatch: pytest.MonkeyPatch) -> _Builders:
    """B and D fill these later, so no test here may depend on what they return."""
    spies = _Builders(practice=AsyncMock(return_value={}), exam=AsyncMock(return_value={}))
    monkeypatch.setattr(practice_snapshot, "build", spies.practice)
    monkeypatch.setattr(exam_snapshot, "build", spies.exam)
    return spies


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@dataclass
class _Seeded:
    session: TutoringSession
    attempt: ProblemAttempt
    problem: Problem


async def _seed(
    db: AsyncSession,
    stage: int | None,
    *,
    status: str = "active",
    withdrawn: bool = False,
) -> _Seeded:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept, quarantined=withdrawn)
    session = await factories.make_session(
        db,
        user_id=TEST_USER_ID,
        course_id=TEST_SPACE_ID,
        concept_id=int(concept.id),
        status=status,
    )
    attempt = await factories.make_attempt(db, session, problem)
    if stage is not None:
        await factories.make_stage_row(db, attempt, stage)
    return _Seeded(session, attempt, problem)


async def _snapshot(db: AsyncSession, seeded: _Seeded) -> dict[str, Any]:
    return await lifecycle.handle_get_session(db=db, neo=None, session_id=int(seeded.session.id))


async def _latch_off_snapshot(
    db: AsyncSession, seeded: _Seeded, monkeypatch: pytest.MonkeyPatch
) -> dict[str, Any]:
    with monkeypatch.context() as off:
        off.delenv("APOLLO_STAGES_TABLES_READY")
        return await _snapshot(db, seeded)


@pytest.mark.parametrize("status", ["active", "ended"])
async def test_latch_on_course_off_without_row_is_todays_payload(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    """Rule 1: a session with no stage row in a course that is not on keeps today's payload."""
    seeded = await _seed(db, None, status=status)
    await factories.make_message(db, seeded.session, attempt_id=int(seeded.attempt.id))
    today = await _latch_off_snapshot(db, seeded, monkeypatch)
    monkeypatch.delenv("APOLLO_STAGES_COURSE_IDS")

    assert await _snapshot(db, seeded) == today


async def test_course_on_without_row_adds_only_stage_4(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contracts 5.5: an active Teach Apollo session of a course that is on gains one key."""
    seeded = await _seed(db, None)
    await factories.make_message(db, seeded.session, attempt_id=int(seeded.attempt.id))
    today = await _latch_off_snapshot(db, seeded, monkeypatch)

    assert await _snapshot(db, seeded) == {**today, "stage": 4}
    assert today["ask_hoot_available"] is True


async def test_stage_row_forces_ask_hoot_off_even_when_course_list_is_emptied(
    db: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Rule 7 and P2: emptying the course list never turns a stage session back into stage 4."""
    seeded = await _seed(db, 5)
    monkeypatch.delenv("APOLLO_STAGES_COURSE_IDS")

    out = await _snapshot(db, seeded)

    assert (out["stage"], out["ask_hoot_available"]) == (5, False)


async def test_message_rows_carry_only_the_public_tutor_fields(db: AsyncSession) -> None:
    """Contracts 6.4: usage, fallback and every other stored field stay on the server."""
    seeded = await _seed(db, 2)
    attempt_id = int(seeded.attempt.id)
    citations = [{"label": "[Textbook, p. 3]", "page": 3}]
    student = await factories.make_message(db, seeded.session, attempt_id=attempt_id)
    hoot = await factories.make_message(
        db,
        seeded.session,
        role="apollo",
        content="What is the first step?",
        attempt_id=attempt_id,
        metadata={
            "intent": "hoot_tutor",
            "tutor": {
                "step": 1,
                "action": "open",
                "citations": citations,
                "usage": {"tokens": 9},
                "fallback": False,
            },
            "aside": {"citations": citations},
        },
    )
    other = await factories.make_message(
        db,
        seeded.session,
        role="apollo",
        content="Tell me more.",
        attempt_id=attempt_id,
        metadata={"intent": "internal_tag", "tutor": {"step": 2}},
    )

    out = await _snapshot(db, seeded)

    assert out["messages"] == [
        {
            "id": student.id,
            "role": "student",
            "content": student.content,
            "turn_index": 0,
        },
        {
            "id": hoot.id,
            "role": "apollo",
            "content": "What is the first step?",
            "turn_index": 1,
            "intent": "hoot_tutor",
            "citations": citations,
            "step": 1,
            "action": "open",
        },
        {"id": other.id, "role": "apollo", "content": "Tell me more.", "turn_index": 2},
    ]


@pytest.mark.parametrize(
    "metadata",
    [{}, {"tutor": "broken"}, {"tutor": {"citations": "broken", "step": "1", "action": 3}}],
)
async def test_malformed_tutor_metadata_does_not_500(
    db: AsyncSession, metadata: dict[str, Any]
) -> None:
    """A bad stored row must not lock the student out of the transcript."""
    seeded = await _seed(db, 1)
    await factories.make_message(
        db,
        seeded.session,
        role="apollo",
        attempt_id=int(seeded.attempt.id),
        metadata={"intent": "hoot_tutor", **metadata},
    )

    (message,) = (await _snapshot(db, seeded))["messages"]

    assert set(message) == {"id", "role", "content", "turn_index", "intent"}


@pytest.mark.parametrize("stage", [None, 1, 5])
@pytest.mark.parametrize("case", ["withdrawn", "replaced", "ended_by_student", "active"])
async def test_closed_reason(db: AsyncSession, stage: int | None, case: str) -> None:
    """P7: why a session is closed is derived, and an active one carries no ``closed`` key."""
    seeded = await _seed(
        db,
        stage,
        status="active" if case == "active" else "ended",
        withdrawn=case == "withdrawn",
    )
    if case in ("withdrawn", "replaced"):
        await factories.make_session(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)
    else:
        # None of these replaced it: an earlier row cannot, so only later ones are made.
        await factories.make_session(
            db, user_id=TEST_USER_ID_2, course_id=TEST_SPACE_ID, status="ended"
        )
        await factories.make_session(
            db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID + 1, status="ended"
        )
        db.add(ChatSession(course_id=TEST_SPACE_ID, user_id=TEST_USER_ID, status="ended"))
        await db.flush()

    out = await _snapshot(db, seeded)

    if case == "active":
        assert "closed" not in out
        return
    expected = "problem_withdrawn" if case == "withdrawn" else case
    assert out["closed"]["reason_code"] == expected
    assert out["closed"]["reason"].endswith(".")


async def test_pulled_problem_is_still_served_without_its_solution(db: AsyncSession) -> None:
    """P7: a stored recap or report still needs its problem, and never the solution."""
    seeded = await _seed(db, 1, status="ended", withdrawn=True)

    problem = (await _snapshot(db, seeded))["problem"]

    assert set(problem) == _PUBLIC_PROBLEM_KEYS
    assert (problem["id"], problem["difficulty"]) == ("p01", "intro")


async def test_pulled_problem_stays_hidden_without_a_stage_row(db: AsyncSession) -> None:
    """Stage 4 keeps today's payload for a pulled problem."""
    seeded = await _seed(db, None, withdrawn=True)

    assert (await _snapshot(db, seeded))["problem"] is None


async def test_pulled_problem_with_a_broken_payload_is_left_out(
    db: AsyncSession, caplog: pytest.LogCaptureFixture
) -> None:
    """An invalid stored problem is logged and omitted, as today, rather than a 500."""
    seeded = await _seed(db, 1, withdrawn=True)
    seeded.problem.reference_solution = {"steps": []}  # type: ignore[assignment]
    await db.flush()

    out = await _snapshot(db, seeded)

    assert out["problem"] is None
    assert "invalid payload" in caplog.text


async def test_ended_session_with_no_current_problem_still_says_why(db: AsyncSession) -> None:
    """A session that never got a problem is closed too, not a 500."""
    session = await factories.make_session(
        db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, status="ended"
    )

    out = await lifecycle.handle_get_session(db=db, neo=None, session_id=int(session.id))

    assert (out["stage"], out["closed"]["reason_code"]) == (4, "ended_by_student")


@pytest.mark.parametrize("stage", [1, 2, 3, 5])
async def test_dispatch_to_practice_and_exam_builders(
    db: AsyncSession, builders: _Builders, stage: int
) -> None:
    """Each stage family adds its own keys, and none of them overrides ``stage`` or ``closed``."""
    seeded = await _seed(db, stage)
    message = await factories.make_message(db, seeded.session, attempt_id=int(seeded.attempt.id))
    called, unused = (
        (builders.exam, builders.practice) if stage == 5 else (builders.practice, builders.exam)
    )
    called.return_value = {"extra": 1, "stage": 99, "closed": {"reason_code": "made_up"}}

    out = await _snapshot(db, seeded)

    assert (out["extra"], out["stage"], "closed" in out) == (1, stage, False)
    unused.assert_not_awaited()
    assert called.await_args is not None
    passed = called.await_args.kwargs
    assert passed["session"].id == seeded.session.id
    assert passed["attempt"].id == seeded.attempt.id
    assert (passed["stage_row"].attempt_id, passed["stage_row"].stage) == (seeded.attempt.id, stage)
    assert [m.id for m in passed["messages"]] == [message.id]
