"""Rule 15 at stages 2 and 3: a real finished Guided and Coached problem move no
number a teacher reads.

Every turn runs ``turn.run_turn``, so the rows are the ones the route writes.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Result, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import StudentProgress, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.guards import load_stage_context
from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice import citations, turn, tutor
from apollo.stages.practice.engine import Action
from apollo.stages.practice.tests import _seed
from apollo.stages.practice.tests._stages import StageModel
from tests.database import test_apollo_practice_teacher_readers_postgres as walkthrough
from tests.database import test_apollo_stage_projections_postgres as projections

pytestmark = pytest.mark.integration

_WHY = "the same water has to pass through a narrower pipe"
_PLAN = "continuity gives the speed and then an energy balance gives the pressure"


@pytest.fixture(autouse=True)
def _turns_without_course_material(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setattr(citations, "retrieve_for_question", AsyncMock(return_value=([], {})))


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> StageModel:
    fake = StageModel()
    monkeypatch.setattr(tutor, "call_structured", fake)
    return fake


def _stated(check: int, number: str, unit: str) -> dict[str, Any]:
    quote = f"{number} {unit}"
    return {"check": check, "number": number, "unit": unit, "quote": quote, "verdict": "same"}


def _answered(check: int, number: str, unit: str) -> dict[str, Any]:
    return {
        "kind": "answer",
        "stated": [_stated(check, number, unit)],
        "gave_reason": True,
        "reason_quote": _WHY,
    }


async def _play(
    db: AsyncSession, seeded: _seed.Seeded, turns: list[tuple[Action, str | None]]
) -> None:
    rev = 0
    for action, message in turns:
        body = await turn.run_turn(
            db,
            context=await load_stage_context(db, session_id=seeded.session_id),
            action=action,
            message=message,
            rev=rev,
            emit=lambda event, data: None,
        )
        rev = body["practice"]["rev"]


async def test_teacher_numbers_unchanged_by_guided_and_coached(
    db_session: AsyncSession, model: StageModel
) -> None:
    cls = await projections._teach_apollo_class(db_session)
    students = (projections._WEAK, projections._STRONG)
    # One active session per student and course: the practice one replaces it.
    await db_session.execute(
        update(TutoringSession)
        .where(TutoringSession.id.in_([cls.sessions[user].id for user in students]))
        .values(status="ended")
    )
    await db_session.commit()
    before = await walkthrough._teacher_reads(db_session, cls.course_id)

    guided = await _seed.seed_scripted(
        db_session, user_id=projections._WEAK, course_id=cls.course_id, stage=GUIDED
    )
    model.judged += [_answered(0, "4", "m/s"), _answered(0, "194000", "Pa")]
    await _play(
        db_session,
        guided,
        [("open", None), ("answer", f"4 m/s, {_WHY}"), ("answer", f"194000 Pa, {_WHY}")],
    )
    coached = await _seed.seed_scripted(
        db_session,
        user_id=projections._STRONG,
        course_id=cls.course_id,
        stage=COACHED,
        name="fluid_bernoulli_01",
    )
    model.judged += [
        {"kind": "answer", "plan_verdict": "reaches", "plan_quote": _PLAN},
        {
            "kind": "answer",
            "matched_step": 1,
            "stated": [_stated(1, "194000", "Pa")],
            "reasons": [{"step": 1, "quote": _WHY}],
        },
    ]
    await _play(
        db_session,
        coached,
        [("open", None), ("answer", _PLAN), ("answer", f"194000 Pa, {_WHY}")],
    )

    found: Result[Any] = await db_session.execute(
        select(StageAttempt.stage)
        .where(
            StageAttempt.attempt_id.in_([guided.attempt_id, coached.attempt_id]),
            StageAttempt.practice_completed_at.is_not(None),
        )
        .order_by(StageAttempt.stage)
    )
    assert list(found.scalars()) == [GUIDED, COACHED]
    xp = await db_session.scalars(
        select(StudentProgress.xp_total).where(StudentProgress.user_id.in_(students))
    )
    assert sorted(xp) == [20, 30]
    assert await walkthrough._teacher_reads(db_session, cls.course_id) == before
