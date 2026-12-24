"""Whole practice turns against each other on real Postgres (contracts 6.4).

The model call is held open while a second request arrives, which only separate
committing connections show.
"""

from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Result, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.persistence.stage_models  # noqa: F401 - registers the tables before create_all
from apollo.agent.structured_llm import StructuredLLMError
from apollo.persistence.models import TutoringMessage, TutoringSession
from apollo.stages.errors import (
    PracticeTurnConflictError,
    PracticeTurnInProgressError,
    SessionClosedError,
    TutorUnavailableError,
)
from apollo.stages.guards import load_stage_context
from apollo.stages.practice import citations, turn, tutor
from apollo.stages.practice.engine import Action
from apollo.stages.practice.tests import _seed
from apollo.stages.practice.tests._model import TurnModel
from database.models import Course

pytestmark = pytest.mark.integration

_Maker = async_sessionmaker[AsyncSession]


@pytest.fixture(autouse=True)
def _turns_without_course_material(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(citations, "retrieve_for_question", AsyncMock(return_value=([], {})))


class _HeldModel(TurnModel):
    """While ``hold`` is set, a call blocks its thread until ``go`` is."""

    def __init__(self) -> None:
        super().__init__()
        self.hold = False
        self.called = threading.Event()
        self.go = threading.Event()
        self.on_call = self._wait

    def _wait(self) -> None:
        self.called.set()
        if self.hold:
            assert self.go.wait(10)


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> Iterator[_HeldModel]:
    fake = _HeldModel()
    monkeypatch.setattr(tutor, "call_structured", fake)
    yield fake
    fake.go.set()


async def _seed_practice(maker: _Maker, slug_prefix: str) -> _seed.Seeded:
    async with maker() as db:
        course = Course(name="Turn race", slug=f"{slug_prefix}-turn", subject_name="Fluids")
        db.add(course)
        await db.flush()
        return await _seed.seed_scripted(db, user_id=str(uuid.uuid4()), course_id=int(course.id))


async def _turn(
    maker: _Maker, seeded: _seed.Seeded, action: Action, rev: int, message: str | None = None
) -> dict[str, Any]:
    async with maker() as db:
        context = await load_stage_context(db, session_id=seeded.session_id)
        return await turn.run_turn(
            db,
            context=context,
            action=action,
            message=message,
            rev=rev,
            emit=lambda event, data: None,
        )


async def _roles(maker: _Maker, session_id: int) -> list[str]:
    async with maker() as db:
        result: Result[Any] = await db.execute(
            select(TutoringMessage.role)
            .where(TutoringMessage.session_id == session_id)
            .order_by(TutoringMessage.turn_index)
        )
        return [str(row.role) for row in result]


async def _held(model: _HeldModel, work: Any) -> asyncio.Task[dict[str, Any]]:
    """``work`` running, stopped inside its first model call."""
    model.hold = True
    model.called.clear()
    task = asyncio.ensure_future(work)
    assert await asyncio.to_thread(model.called.wait, 10)
    return task


async def test_two_concurrent_answers_make_one_model_call(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel
) -> None:
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_practice(maker, slug_prefix)
    rev = (await _turn(maker, seeded, "open", 0))["practice"]["rev"]
    model.calls.clear()
    first = await _held(model, _turn(maker, seeded, "answer", rev, "4 m/s"))

    with pytest.raises(PracticeTurnInProgressError):
        await _turn(maker, seeded, "answer", rev + 1, "4 m/s")
    with pytest.raises((PracticeTurnInProgressError, PracticeTurnConflictError)):
        await _turn(maker, seeded, "answer", rev, "4 m/s")
    model.go.set()
    await first

    assert model.purposes() == ["tutor_writer"]
    assert await _roles(maker, seeded.session_id) == ["apollo", "student", "apollo"]


async def test_two_concurrent_opens_store_one_opening(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel
) -> None:
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_practice(maker, slug_prefix)

    outcomes = await asyncio.gather(
        *(_turn(maker, seeded, "open", 0) for _ in range(2)), return_exceptions=True
    )

    lost = [o for o in outcomes if isinstance(o, BaseException)]
    won = [o for o in outcomes if isinstance(o, dict)]
    assert all(isinstance(o, PracticeTurnInProgressError | PracticeTurnConflictError) for o in lost)
    assert len({o["reply"]["id"] for o in won}) == 1
    assert model.purposes() == ["tutor_writer"]
    assert await _roles(maker, seeded.session_id) == ["apollo"]


async def test_release_after_model_failure_lets_the_next_turn_in(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel
) -> None:
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_practice(maker, slug_prefix)
    rev = (await _turn(maker, seeded, "open", 0))["practice"]["rev"]
    model.replies.append(StructuredLLMError("transport"))
    with pytest.raises(TutorUnavailableError):
        await _turn(maker, seeded, "answer", rev, "4 m/s")

    # The claim went up by one and its release by one more.
    retried = await _turn(maker, seeded, "retry", rev + 2)

    assert retried["practice"]["steps"][0]["status"] == "own"
    assert await _roles(maker, seeded.session_id) == ["apollo", "student", "apollo"]


async def test_turn_accepted_before_the_session_ended_completes_and_later_ones_are_refused(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel
) -> None:
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_practice(maker, slug_prefix)
    rev = (await _turn(maker, seeded, "open", 0))["practice"]["rev"]
    first = await _held(model, _turn(maker, seeded, "answer", rev, "4 m/s"))
    async with maker() as db:
        await db.execute(
            update(TutoringSession)
            .where(TutoringSession.id == seeded.session_id)
            .values(status="ended")
        )
        await db.commit()

    model.go.set()
    finished = await first
    with pytest.raises(SessionClosedError):
        await _turn(maker, seeded, "answer", finished["practice"]["rev"], "194000 Pa")

    assert await _roles(maker, seeded.session_id) == ["apollo", "student", "apollo"]
