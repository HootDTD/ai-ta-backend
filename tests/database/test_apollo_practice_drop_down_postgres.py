"""Rule 21 on real Postgres: a session that dropped a stage is recorded and paid at
the lowest stage it used (contracts 6.4, 6.6).

The turns run the real engine and the real store on the two-step fluid script.
"""

from __future__ import annotations

import asyncio
import dataclasses
import uuid
from typing import Any

import pytest
from sqlalchemy import Result, select, update
from sqlalchemy.exc import NoResultFound
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.persistence.stage_models  # noqa: F401 - registers the tables before create_all
from apollo.persistence.models import Concept, Problem, StudentProgress, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import (
    PracticeFinishedError,
    PracticeTurnConflictError,
    PracticeTurnInProgressError,
)
from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice import turn_store
from apollo.stages.practice.engine import (
    Action,
    JudgeResult,
    StatedValue,
    StepReason,
    Transition,
    decide,
)
from apollo.stages.practice.tests import _builders, _seed
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.tests import factories
from database.models import Course
from tests.database import _stages_runtime_db

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_Maker = async_sessionmaker[AsyncSession]
_LOST = (PracticeTurnInProgressError, PracticeTurnConflictError, PracticeFinishedError)
_SPEED, _PRESSURE = _seed.ANSWERS
_OWNER = "00000000-0000-4000-8000-0000000000c1"
_OTHER = "00000000-0000-4000-8000-0000000000c2"


@pytest.fixture(autouse=True)
def _latch_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")


async def _seed_coached(maker: _Maker, slug_prefix: str) -> _seed.Seeded:
    """A Coached practice of a hard problem (difficulty multiplier 2)."""
    async with maker() as db:
        course = Course(name="Drop", slug=f"{slug_prefix}-drop", subject_name="Fluids")
        db.add(course)
        await db.flush()
        return await _seed.seed(
            db,
            user_id=str(uuid.uuid4()),
            course_id=int(course.id),
            stage=COACHED,
            difficulty="hard",
        )


async def _another_attempt(db: AsyncSession, first: _seed.Seeded, stage: int) -> _seed.Seeded:
    """The same student starting the same problem again."""
    problem = await db.get(Problem, first.problem_id)
    concept = await db.get(Concept, first.concept_id)
    assert problem is not None and concept is not None
    # A student has one active session in a course.
    await db.execute(
        update(TutoringSession)
        .where(TutoringSession.user_id == first.user_id)
        .values(status="ended")
    )
    session = await factories.make_session(
        db,
        user_id=first.user_id,
        course_id=first.course_id,
        concept_id=int(concept.id),
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, stage)
    seeded = _seed.Seeded(
        user_id=first.user_id,
        course_id=first.course_id,
        concept_id=first.concept_id,
        session_id=int(session.id),
        attempt_id=int(attempt.id),
        problem_id=first.problem_id,
    )
    await db.commit()
    return seeded


def _walked(accepted: turn_store.AcceptedTurn, action: Action, message: str | None) -> Transition:
    """The engine's answer to one turn. A typed answer comes with its reason."""
    script = _seed.script()
    if action == "open":
        return _builders.opened(script, stage=accepted.stage)
    assert accepted.state is not None
    if action != "answer":
        return decide(accepted.state, script, accepted.stage, action, None, None)
    assert message is not None
    result = _builders.judge().model_copy(update={"gave_reason": True, "reason_quote": "x"})
    if accepted.stage == COACHED:
        value, unit = message.split(" ")
        result = JudgeResult(
            kind="answer",
            stated=[StatedValue(check=1, number=value, unit=unit, quote=value, verdict="same")],
            reasons=[StepReason(step=1, quote="x")],  # the pressure step, 0-based
        )
    return _builders.answer(accepted.state, script, Turn(message, result), stage=accepted.stage)


async def _turn(
    db: AsyncSession,
    seeded: _seed.Seeded,
    action: Action,
    rev: int,
    message: str | None = None,
) -> turn_store.FinishedTurn:
    accepted = await _seed.accept(db, seeded, action, rev, message)
    return await _seed.finish(db, seeded, accepted, _walked(accepted, action, message))


async def _stored(db: AsyncSession, seeded: _seed.Seeded) -> tuple[Any, ...]:
    """(stage, started stage, XP awarded, rev) of the attempt's stage row."""
    rows: Result[Any] = await db.execute(
        select(
            StageAttempt.stage,
            StageAttempt.started_stage,
            StageAttempt.xp_awarded,
            StageAttempt.practice_rev,
        ).where(StageAttempt.attempt_id == seeded.attempt_id)
    )
    return tuple(rows.one())


async def _total_xp(db: AsyncSession, seeded: _seed.Seeded) -> int:
    total = await db.scalar(
        select(StudentProgress.xp_total).where(StudentProgress.user_id == seeded.user_id)
    )
    return int(total or 0)


async def _guided_at_last_step(db: AsyncSession, seeded: _seed.Seeded) -> int:
    """Open Coached, drop to Guided and answer the first step."""
    rev = (await _turn(db, seeded, "open", 0)).rev
    rev = (await _turn(db, seeded, "more_help", rev)).rev
    return (await _turn(db, seeded, "answer", rev, _SPEED)).rev


async def test_drop_down_then_finish_pays_lowest_stage(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 21: Coached dropped to Guided is recorded and paid as Guided, once;
    two drops are recorded and paid as Walkthrough."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_coached(maker, slug_prefix)

    async with maker() as db:
        rev = await _guided_at_last_step(db, seeded)
        done = await _turn(db, seeded, "answer", rev, _PRESSURE)

        assert await _stored(db, seeded) == (GUIDED, COACHED, 40, done.rev)
        assert await _total_xp(db, seeded) == 40
        assert done.recap is not None
        assert (done.recap["stage"], done.recap["started_stage"]) == (GUIDED, COACHED)
        with pytest.raises(PracticeFinishedError):
            await _turn(db, seeded, "answer", done.rev, _PRESSURE)
        assert await _total_xp(db, seeded) == 40

        twice = await _another_attempt(db, seeded, COACHED)
        rev = (await _turn(db, twice, "open", 0)).rev
        rev = (await _turn(db, twice, "more_help", rev)).rev
        rev = (await _turn(db, twice, "more_help", rev)).rev
        rev = (await _turn(db, twice, "answer", rev, _SPEED)).rev
        done = await _turn(db, twice, "answer", rev, _PRESSURE)

        assert await _stored(db, twice) == (WALKTHROUGH, COACHED, 20, done.rev)
        assert await _total_xp(db, seeded) == 60


@pytest.mark.parametrize("order", ["more_help_first", "answer_first", "together"])
async def test_more_help_racing_completion_pays_recorded_stage(
    pg_committing_sessions: tuple[_Maker, str], order: str
) -> None:
    """Rule 21: of a drop and the finishing answer sent with one rev, one is
    accepted, and the XP is always that of the stage recorded."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_coached(maker, slug_prefix)
    async with maker() as db:
        rev = await _guided_at_last_step(db, seeded)
    sent: dict[str, tuple[Action, str | None]] = {
        "more_help": ("more_help", None),
        "answer": ("answer", _PRESSURE),
    }

    async def _send(name: str) -> turn_store.FinishedTurn:
        action, message = sent[name]
        async with maker() as db:
            return await _turn(db, seeded, action, rev, message)

    if order == "together":
        results = await asyncio.gather(*map(_send, sent), return_exceptions=True)
        refused = [r for r in results if isinstance(r, BaseException)]
        assert len(refused) == 1 and isinstance(refused[0], _LOST), results
    else:
        first = order.removesuffix("_first")
        second = next(name for name in sent if name != first)
        action, message = sent[first]
        async with maker() as db:
            accepted = await _seed.accept(db, seeded, action, rev, message)
            with pytest.raises(PracticeTurnInProgressError):
                await _send(second)
            await _seed.finish(db, seeded, accepted, _walked(accepted, action, message))

    async with maker() as db:
        stage, _, xp, held = await _stored(db, seeded)
        assert (stage, xp) in ((GUIDED, 40), (WALKTHROUGH, None))
        if order != "together":
            assert stage == (WALKTHROUGH if order == "more_help_first" else GUIDED)
        if xp is None:  # the drop won: the same answer now finishes a Walkthrough
            done = await _turn(db, seeded, "answer", held, _PRESSURE)
            assert await _stored(db, seeded) == (WALKTHROUGH, COACHED, 20, done.rev)
        assert await _total_xp(db, seeded) == (20 if stage == WALKTHROUGH else 40)


async def test_repeat_rule_uses_recorded_stage(
    pg_committing_sessions: tuple[_Maker, str],
) -> None:
    """Rule 21: a drop from Coached to Guided counts as a Guided finish, not a Coached one."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_coached(maker, slug_prefix)

    async with maker() as db:
        rev = await _guided_at_last_step(db, seeded)
        await _turn(db, seeded, "answer", rev, _PRESSURE)

        guided = await _another_attempt(db, seeded, GUIDED)
        rev = (await _turn(db, guided, "open", 0)).rev
        rev = (await _turn(db, guided, "answer", rev, _SPEED)).rev
        done = await _turn(db, guided, "answer", rev, _PRESSURE)
        assert (await _stored(db, guided))[:3] == (GUIDED, GUIDED, 10)
        assert done.recap is not None and done.recap["repeat"] is True

        # Before any Coached finish: Guided is done, so this drop is a repeat.
        dropped = await _another_attempt(db, seeded, COACHED)
        rev = await _guided_at_last_step(db, dropped)
        done = await _turn(db, dropped, "answer", rev, _PRESSURE)
        assert (await _stored(db, dropped))[:3] == (GUIDED, COACHED, 10)
        assert done.recap is not None and done.recap["repeat"] is True

        coached = await _another_attempt(db, seeded, COACHED)
        rev = (await _turn(db, coached, "open", 0)).rev
        done = await _turn(db, coached, "answer", rev, _PRESSURE)
        assert (await _stored(db, coached))[:3] == (COACHED, COACHED, 60)
        assert done.recap is not None and done.recap["repeat"] is False


@pytest.mark.parametrize("stage", [COACHED, WALKTHROUGH])
async def test_finish_never_raises_the_stage(
    pg_committing_sessions: tuple[_Maker, str], stage: int
) -> None:
    """Rule 21: a turn records its own stage or the one below; anything else writes nothing."""
    maker, slug_prefix = pg_committing_sessions
    seeded = await _seed_coached(maker, slug_prefix)

    async with maker() as db:
        rev = (await _turn(db, seeded, "open", 0)).rev
        rev = (await _turn(db, seeded, "more_help", rev)).rev  # now Guided
        accepted = await _seed.accept(db, seeded, "answer", rev, _SPEED)
        transition = _walked(accepted, "answer", _SPEED)
        before = await _stored(db, seeded)

        # Raising to Coached from the Guided claim, and dropping two at once from Coached.
        claimed, written = (GUIDED, COACHED) if stage == COACHED else (COACHED, WALKTHROUGH)
        with pytest.raises(ValueError, match="stage"):
            await turn_store.finish_turn(
                db,
                accepted=dataclasses.replace(accepted, stage=claimed),
                context=await _seed.context(db, seeded),
                state=transition.state,
                stage=written,
                reply=_seed.reply("no", "answer"),
            )

        assert await _stored(db, seeded) == before
        await _seed.finish(db, seeded, accepted, transition)
        assert (await _stored(db, seeded))[0] == GUIDED


async def test_lowering_the_stage_touches_only_the_owners_row(migrated_stages_db: str) -> None:
    """Rule 23: as ``app_runtime``, a drop lowers the owner's row and no other student's."""
    async with _stages_runtime_db.stages_session(migrated_stages_db) as db:
        course = await factories.make_course(db)
        for user_id in (_OWNER, _OTHER):
            await _stages_runtime_db.add_user(db, user_id, int(course.id), "student")
        mine = await _seed.seed(db, user_id=_OWNER, course_id=int(course.id), stage=COACHED)
        theirs = await _seed.seed(db, user_id=_OTHER, course_id=int(course.id), stage=COACHED)
        await _stages_runtime_db.as_runtime(db, _OWNER)
        rev = (await _turn(db, mine, "open", 0)).rev
        accepted = await _seed.accept(db, mine, "more_help", rev)
        dropped = _walked(accepted, "more_help", None)
        context = await _seed.context(db, mine)

        await _stages_runtime_db.as_runtime(db, _OTHER)
        with pytest.raises(NoResultFound):
            await turn_store.finish_turn(
                db,
                accepted=accepted,
                context=context,
                state=dropped.state,
                stage=dropped.stage,
                reply=_seed.reply("not mine", "more_help"),
            )

        await _stages_runtime_db.as_runtime(db, _OWNER)
        await _seed.finish(db, mine, accepted, dropped)

        await _stages_runtime_db.as_owner(db)
        assert (await _stored(db, mine))[0] == GUIDED
        assert await _stored(db, theirs) == (COACHED, COACHED, None, 0)
