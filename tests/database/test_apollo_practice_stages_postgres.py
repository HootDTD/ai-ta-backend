"""Guided turns against each other on real Postgres (contracts 6.4).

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
from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.persistence.stage_models  # noqa: F401 - registers the tables before create_all
from apollo.persistence.models import TutoringMessage
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import PracticeTurnConflictError, PracticeTurnInProgressError
from apollo.stages.guards import load_stage_context
from apollo.stages.model import GUIDED, WALKTHROUGH
from apollo.stages.practice import citations, turn, tutor
from apollo.stages.practice.engine import Action
from apollo.stages.practice.state import load_state
from apollo.stages.practice.tests import _seed
from apollo.stages.practice.tests._stages import StageModel
from database.models import Course

pytestmark = pytest.mark.integration

_Maker = async_sessionmaker[AsyncSession]
_LOST = (PracticeTurnInProgressError, PracticeTurnConflictError)


@pytest.fixture(autouse=True)
def _turns_without_course_material(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(citations, "retrieve_for_question", AsyncMock(return_value=([], {})))


class _HeldModel(StageModel):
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


async def _seed_guided(maker: _Maker, slug_prefix: str) -> _seed.Seeded:
    async with maker() as db:
        course = Course(name="Stage race", slug=f"{slug_prefix}-stages", subject_name="Fluids")
        db.add(course)
        await db.flush()
        return await _seed.seed_scripted(
            db, user_id=str(uuid.uuid4()), course_id=int(course.id), stage=GUIDED
        )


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


async def _stored(maker: _Maker, seeded: _seed.Seeded) -> tuple[int, list[int], int]:
    """(stage, steps done, hints used)."""
    async with maker() as db:
        result: Result[Any] = await db.execute(
            select(StageAttempt.stage, StageAttempt.practice_state).where(
                StageAttempt.attempt_id == seeded.attempt_id
            )
        )
        row = result.one()
    state = load_state(row.practice_state)
    assert state is not None
    return int(row.stage), state.done_steps, state.hints_used


@pytest.mark.parametrize("first", ["more_help", "answer"])
async def test_more_help_racing_answer_equals_a_serial_order(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel, first: str
) -> None:
    """Rule 21: a drop and an answer sent with one rev never interleave; the loser
    writes nothing, and sent again it follows the winner."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_guided(maker, slug_prefix)
    rev = (await _turn(maker, seeded, "open", 0))["practice"]["rev"]
    sent: dict[Action, str | None] = {"more_help": None, "answer": "4 m/s"}
    winner: Action = "more_help" if first == "more_help" else "answer"
    loser: Action = "answer" if first == "more_help" else "more_help"
    model.hold = True
    model.called.clear()
    held = asyncio.ensure_future(_turn(maker, seeded, winner, rev, sent[winner]))
    assert await asyncio.to_thread(model.called.wait, 10)

    for stale in (rev, rev + 1):  # before and after it could have seen the claim
        with pytest.raises(_LOST):
            await _turn(maker, seeded, loser, stale, sent[loser])
    model.go.set()
    won = await held
    model.hold = False
    await _turn(maker, seeded, loser, won["practice"]["rev"], sent[loser])

    assert await _stored(maker, seeded) == (WALKTHROUGH, [0], 0)
    assert (await _roles(maker, seeded.session_id)).count("student") == 1


async def test_two_concurrent_hints_spend_one(
    pg_committing_sessions: tuple[_Maker, str], model: _HeldModel
) -> None:
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_guided(maker, slug_prefix)
    rev = (await _turn(maker, seeded, "open", 0))["practice"]["rev"]

    outcomes = await asyncio.gather(
        *(_turn(maker, seeded, "hint", rev) for _ in range(2)), return_exceptions=True
    )

    assert len([o for o in outcomes if isinstance(o, _LOST)]) == 1
    assert await _stored(maker, seeded) == (GUIDED, [], 1)
    assert await _roles(maker, seeded.session_id) == ["apollo", "apollo"]
