"""An attempt at a practice stage, and turns run through the store, for both databases."""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemStepScript
from apollo.stages.guards import StageContext, load_stage_context
from apollo.stages.practice import turn_store
from apollo.stages.practice.engine import Action, Transition
from apollo.stages.practice.tests import _builders
from apollo.stages.script_schema import StoredScript, script_sha
from apollo.stages.scripts import solution_fingerprint
from apollo.stages.tests import factories


@dataclass(frozen=True)
class Seeded:
    user_id: str
    course_id: int
    concept_id: int
    session_id: int
    attempt_id: int
    problem_id: int


async def seed(
    db: AsyncSession,
    *,
    user_id: str,
    course_id: int,
    stage: int = 1,
    difficulty: str = "intro",
    opened: bool = False,
) -> Seeded:
    """Commits: a practice session whose problem has a usable script."""
    concept = await factories.make_concept(db, course_id)
    problem = await factories.make_problem(db, concept, difficulty=difficulty)
    session = await factories.make_session(
        db, user_id=user_id, course_id=course_id, concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, stage, opened=opened)
    await factories.make_usable_script(db, problem)
    seeded = Seeded(
        user_id=user_id,
        course_id=course_id,
        concept_id=int(concept.id),
        session_id=int(session.id),
        attempt_id=int(attempt.id),
        problem_id=int(problem.id),
    )
    await db.commit()
    return seeded


async def seed_scripted(
    db: AsyncSession,
    *,
    user_id: str,
    course_id: int,
    written: StoredScript | None = None,
    name: str = "fluid_bernoulli_01",
    stage: int = 1,
) -> Seeded:
    """Commits: a practice session on a packaged problem with its real step script,
    so the turn path can run on it. ``written`` defaults to the two numeric steps."""
    written = written or script()
    concept = await factories.make_concept(db, course_id)
    problem = Problem.from_pydantic_payload(
        _builders.problem_payload(name), course_id=course_id, concept_id=int(concept.id), tier=2
    )
    db.add(problem)
    await db.flush()
    session = await factories.make_session(
        db, user_id=user_id, course_id=course_id, concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(db, session, problem)
    await factories.make_stage_row(db, attempt, stage)
    db.add(
        ProblemStepScript(
            problem_id=problem.id,
            course_id=course_id,
            status="usable",
            script=written.model_dump(mode="json"),
            script_sha=script_sha(written),
            solution_fingerprint=solution_fingerprint(problem),
        )
    )
    seeded = Seeded(
        user_id=user_id,
        course_id=course_id,
        concept_id=int(concept.id),
        session_id=int(session.id),
        attempt_id=int(attempt.id),
        problem_id=int(problem.id),
    )
    await db.commit()
    return seeded


def script() -> StoredScript:
    """Two numeric steps: v2 = 4 m/s, then P2 = 194000 Pa."""
    return _builders.fluid_numeric()


ANSWERS = ("4 m/s", "194000 Pa")


def transitions() -> list[Transition]:
    """The open turn and the two answers that finish the problem."""
    played = _builders.play(script(), *ANSWERS)
    assert played[-1].completes
    return played


def reply(content: str = "What is the first step?", action: str = "open") -> turn_store.Reply:
    return turn_store.Reply(
        content=content, step=1, action=action, citations=[], usage={}, fallback=False
    )


async def context(db: AsyncSession, seeded: Seeded) -> StageContext:
    return await load_stage_context(db, session_id=seeded.session_id)


async def accept(
    db: AsyncSession, seeded: Seeded, action: Action, rev: int, message: str | None = None
) -> turn_store.AcceptedTurn:
    return await turn_store.accept_turn(
        db, context=await context(db, seeded), action=action, message=message, client_rev=rev
    )


async def finish(
    db: AsyncSession,
    seeded: Seeded,
    accepted: turn_store.AcceptedTurn,
    transition: Transition,
    content: str = "Good.",
) -> turn_store.FinishedTurn:
    return await turn_store.finish_turn(
        db,
        accepted=accepted,
        context=await context(db, seeded),
        state=transition.state,
        stage=transition.stage,
        reply=reply(content, "open" if transition.kind == "open" else "answer"),
        completion=script() if transition.completes else None,
    )


async def run_to_last_step(db: AsyncSession, seeded: Seeded) -> int:
    """Open and answer the first step. Returns the rev the client then holds."""
    opened, first, _ = transitions()
    accepted = await accept(db, seeded, "open", 0)
    finished = await finish(db, seeded, accepted, opened)
    accepted = await accept(db, seeded, "answer", finished.rev, ANSWERS[0])
    return (await finish(db, seeded, accepted, first)).rev


async def finish_problem(db: AsyncSession, seeded: Seeded, rev: int) -> turn_store.FinishedTurn:
    accepted = await accept(db, seeded, "answer", rev, ANSWERS[1])
    return await finish(db, seeded, accepted, transitions()[2])
