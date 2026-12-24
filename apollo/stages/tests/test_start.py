"""Starting a session with a stage, and what a Teach Apollo selection skips
(contracts 5.1 and 5.2 as amended by section 13)."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy import Result, event, func, select
from sqlalchemy.ext.asyncio import AsyncSession

import apollo.handlers.next as next_module
import apollo.hoot_bridge.session_init as session_init
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.errors import PoolExhaustedError, ProblemNotFoundError
from apollo.persistence.models import Concept, Problem, ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import exam, practice
from apollo.stages.errors import (
    ProblemAlreadyPracticedError,
    ProblemRequiredError,
    StageNotAvailableError,
    StagesNotEnabledError,
)
from apollo.stages.tests import factories

_COURSE_LIST = "APOLLO_STAGES_COURSE_IDS"


def _serve(
    monkeypatch: pytest.MonkeyPatch, practice_stages: tuple[int, ...], exam_stages: tuple[int, ...]
) -> None:
    monkeypatch.setattr(practice, "SERVED_STAGES", practice_stages)
    monkeypatch.setattr(exam, "SERVED_STAGES", exam_stages)


def _turn_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv(_COURSE_LIST, str(TEST_SPACE_ID))


@pytest.fixture(autouse=True)
def _all_stages_served(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, (1, 2, 3), (5,))
    monkeypatch.setenv("APOLLO_SESSION_PERSONALIZATION_ENABLED", "0")


@dataclass
class _Env:
    db: AsyncSession
    concept: Concept
    statements: list[str]

    @property
    def concept_id(self) -> int:
        return int(self.concept.id)

    async def problem(self, code: str, difficulty: str = "intro", **kwargs: Any) -> Problem:
        problem = await factories.make_problem(self.db, self.concept, code, difficulty, **kwargs)
        await factories.make_usable_script(self.db, problem)
        await self.db.commit()
        return problem

    async def walked_through(self, problem: Problem) -> None:
        session = await factories.make_session(
            self.db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, status="ended"
        )
        attempt = await factories.make_attempt(self.db, session, problem)
        await factories.make_stage_row(self.db, attempt, 1, opened=True)
        await self.db.commit()

    async def start(
        self, *, problem_id: str | None = None, difficulty: str = "intro", **kwargs: Any
    ) -> dict[str, Any]:
        return await session_init.init_session_direct(
            db=self.db,
            user_id=TEST_USER_ID,
            search_space_id=TEST_SPACE_ID,
            concept_id=self.concept_id,
            difficulty=difficulty,
            problem_id=problem_id,
            **kwargs,
        )

    async def from_hoot(self) -> dict[str, Any]:
        return await session_init.init_session_from_hoot(
            db=self.db,
            user_id=TEST_USER_ID,
            search_space_id=TEST_SPACE_ID,
            hoot_transcript="Why does F = ma?",
            difficulty="intro",
        )

    async def next(self, session_id: int) -> dict[str, Any]:
        return await next_module.handle_next(db=self.db, session_id=session_id, difficulty="intro")

    async def count(self, model: type) -> int:
        return int(await self.db.scalar(select(func.count()).select_from(model)) or 0)

    async def stage_rows(self) -> list[tuple[Any, ...]]:
        result: Result[Any] = await self.db.execute(
            select(
                StageAttempt.attempt_id,
                StageAttempt.course_id,
                StageAttempt.user_id,
                StageAttempt.problem_id,
                StageAttempt.stage,
                StageAttempt.started_stage,
            )
        )
        return [tuple(row) for row in result]


@pytest.fixture
async def env(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[_Env]:
    engine = await factories.create_sqlite_stage_db()
    statements: list[str] = []

    def _record(*args: Any) -> None:
        statements.append(args[2])

    async with AsyncSession(engine, expire_on_commit=False) as db:
        concept = await factories.make_concept(db, TEST_SPACE_ID)
        await db.commit()
        monkeypatch.setattr(session_init, "infer_concept_id", lambda **_kwargs: int(concept.id))
        event.listen(engine.sync_engine, "before_cursor_execute", _record)
        yield _Env(db, concept, statements)
    await engine.dispose()


@pytest.fixture
def grounding(monkeypatch: pytest.MonkeyPatch) -> Iterator[MagicMock]:
    monkeypatch.setenv("INTERACTION1", "1")
    spy = MagicMock()
    monkeypatch.setattr(session_init, "_schedule_grounding_bundle", spy)
    yield spy


@pytest.mark.parametrize("latch", ["", "1"])
@pytest.mark.parametrize("stage", [1, 2, 3, 5])
async def test_stage_on_course_off_is_stages_not_enabled_with_no_query(
    env: _Env, monkeypatch: pytest.MonkeyPatch, latch: str, stage: int
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", latch)

    with pytest.raises(StagesNotEnabledError):
        await env.start(problem_id="p01", stage=stage)

    assert env.statements == []


@pytest.mark.parametrize("stage", [1, 2, 3, 5])
async def test_unimplemented_stage_is_stage_not_available(
    env: _Env, monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    _turn_on(monkeypatch)
    _serve(monkeypatch, (), ())

    with pytest.raises(StageNotAvailableError):
        await env.start(problem_id="p01", stage=stage)

    assert env.statements == []


@pytest.mark.parametrize("stage", [1, 2, 3, 5])
async def test_stage_start_without_a_problem_is_problem_required(
    env: _Env, monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    _turn_on(monkeypatch)
    await env.problem("p01")

    with pytest.raises(ProblemRequiredError):
        await env.start(stage=stage)

    assert await env.count(TutoringSession) == 0


@pytest.mark.parametrize("stage", [1, 2, 3, 5])
async def test_stage_start_writes_its_stage_row(
    env: _Env, monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    _turn_on(monkeypatch)
    problem = await env.problem("p01")

    started = await env.start(problem_id="p01", stage=stage)

    assert started["stage"] == stage
    assert await env.stage_rows() == [
        (started["attempt_id"], TEST_SPACE_ID, TEST_USER_ID, problem.id, stage, stage)
    ]


@pytest.mark.parametrize("stage", [None, 4])
async def test_stage_4_start_writes_no_stage_row(
    env: _Env, monkeypatch: pytest.MonkeyPatch, stage: int | None
) -> None:
    _turn_on(monkeypatch)
    await env.problem("p01")

    await env.start(problem_id="p01", stage=stage)
    await env.start(stage=stage)

    assert await env.count(ProblemAttempt) == 2
    assert await env.stage_rows() == []


async def test_course_on_echoes_stage_and_course_off_has_no_key(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    await env.problem("p01")
    off = [await env.start(problem_id="p01"), await env.start(stage=4), await env.from_hoot()]
    assert all("stage" not in payload for payload in off)

    _turn_on(monkeypatch)
    on = [await env.start(problem_id="p01"), await env.start(stage=4), await env.from_hoot()]
    assert [payload["stage"] for payload in on] == [4, 4, 4]


@pytest.mark.parametrize(("stage", "scheduled"), [(1, 0), (2, 0), (3, 0), (4, 1), (5, 1)])
async def test_grounding_is_built_only_for_graded_stages(
    env: _Env,
    monkeypatch: pytest.MonkeyPatch,
    grounding: MagicMock,
    stage: int,
    scheduled: int,
) -> None:
    _turn_on(monkeypatch)
    await env.problem("p01")

    await env.start(problem_id="p01", stage=stage)

    assert grounding.call_count == scheduled


@pytest.mark.parametrize("latch", ["", "1"])
async def test_selector_kwargs_are_todays_when_course_is_off(
    env: _Env, monkeypatch: pytest.MonkeyPatch, latch: str
) -> None:
    """With the latch on and nothing practised, the same call as with it off."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", latch)
    first = await env.problem("p01")
    await env.problem("p02")
    session_id = (await env.start(problem_id="p01"))["session_id"]
    pool = await session_init.list_problems_for_concept(
        env.db, concept_id=env.concept_id, search_space_id=TEST_SPACE_ID
    )
    selector = AsyncMock(return_value=pool[1])
    monkeypatch.setattr(session_init, "select_problem_personalized", selector)
    monkeypatch.setattr(next_module, "select_problem_personalized", selector)
    today = {
        "user_id": TEST_USER_ID,
        "search_space_id": TEST_SPACE_ID,
        "concept_id": env.concept_id,
        "difficulty": "intro",
    }

    await env.next(session_id)
    selector.assert_awaited_with(env.db, **today, attempted_ids=[first.id])
    await env.start()
    selector.assert_awaited_with(env.db, **today, attempted_ids=[])
    await env.from_hoot()
    selector.assert_awaited_with(env.db, **today, attempted_ids=[])


@pytest.mark.parametrize("listed", ["", str(TEST_SPACE_ID)])
async def test_next_and_hoot_handoff_skip_practised_problems(
    env: _Env, monkeypatch: pytest.MonkeyPatch, listed: str
) -> None:
    """The protection follows the latch, listed course or not (P2)."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv(_COURSE_LIST, listed)
    walked = await env.problem("p01")
    await env.problem("p02")
    await env.problem("p03")
    await env.walked_through(walked)

    assert (await env.from_hoot())["problem"]["id"] == "p02"
    started = await env.start()
    assert started["problem"]["id"] == "p02"
    assert (await env.next(started["session_id"]))["problem"]["id"] == "p03"


@pytest.mark.parametrize("listed", ["", str(TEST_SPACE_ID)])
async def test_explicit_pick_of_a_practised_problem_is_refused(
    env: _Env, monkeypatch: pytest.MonkeyPatch, listed: str
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv(_COURSE_LIST, listed)
    walked = await env.problem("p01")
    await env.walked_through(walked)
    sessions = await env.count(TutoringSession)

    with pytest.raises(ProblemAlreadyPracticedError):
        await env.start(problem_id="p01")

    assert await env.count(TutoringSession) == sessions
    # Practising it again is allowed.
    _turn_on(monkeypatch)
    assert (await env.start(problem_id="p01", stage=2))["stage"] == 2


async def test_held_back_problem_is_not_found_at_stage_4(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS", str(TEST_SPACE_ID))
    await env.problem("p01", model_written=True)

    with pytest.raises(ProblemNotFoundError):
        await env.start(problem_id="p01")
    with pytest.raises(PoolExhaustedError):
        await env.start()


async def test_practised_exclusion_that_empties_pool_is_pool_exhausted(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    _turn_on(monkeypatch)
    walked = await env.problem("p01")
    session_id = (await env.start(problem_id="p01"))["session_id"]
    await env.walked_through(walked)

    with pytest.raises(PoolExhaustedError):
        await env.start()
    with pytest.raises(PoolExhaustedError):
        await env.from_hoot()
    assert await env.count(TutoringSession) == 2
    active = await env.db.scalar(
        select(TutoringSession.id).where(TutoringSession.status == "active")
    )
    assert active == session_id
