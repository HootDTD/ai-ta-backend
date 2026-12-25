"""The guards as the routes of ``apollo/api.py`` apply them (contracts section 4).

The handlers below a guard are replaced, so a refusal is proved by the status
and by the handler never running. Tests about a stored grade run the real
``handle_done``.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from typing import Any, TypeVar
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from httpx import Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.api as apollo_api
import apollo.auth_deps as deps
import apollo.handlers.next as next_module
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID, TEST_USER_ID_2
from apollo.errors import CoverageGradingError
from apollo.handlers.chat_stream import get_turn_session_opener
from apollo.handlers.done import handle_done
from apollo.persistence.models import Problem, ProblemAttempt, TutoringSession
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import exam as exam_stages
from apollo.stages import practice, topup_hook
from apollo.stages.exam import submit as exam_submit
from apollo.stages.guards import StageContext, require_stage_session
from apollo.stages.tests import _off_baseline, factories
from apollo.stages.tests._off_baseline import ROUTES, _patch_handlers, _record_route
from apollo.stages.tests._off_baseline import _statement_log as statement_log
from apollo.tests.test_api_browse import _auth_as, _sqlite_create_all
from auth import AuthContext
from database.models import Base
from database.session import get_db_session

_HEADERS = {"Authorization": "Bearer tok"}
_KG_ROUTES = ("kg_challenge", "kg_paraphrase", "kg_skip", "kg_trace")
_TEACH_ROUTES = ("chat", "chat_stream", "retry", "next", "restart_problem", *_KG_ROUTES)

_T = TypeVar("_T")


@dataclass(frozen=True)
class _Seeded:
    session_id: int
    attempt_id: int
    problem_id: int
    concept_id: int


@dataclass
class _Env:
    app: FastAPI
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]
    mocks: dict[str, MagicMock]
    statements: list[list[object]]

    def run(self, work: Callable[[AsyncSession], Awaitable[_T]]) -> _T:
        async def _go() -> _T:
            async with self.sessions() as db:
                result = await work(db)
                await db.commit()
                return result

        return asyncio.run(_go())

    def seed(
        self,
        stage: int | None,
        *,
        result: str | None = None,
        withdrawn: bool = False,
        practised: bool = False,
        course_id: int = TEST_SPACE_ID,
    ) -> _Seeded:
        """A current session at ``stage``; ``practised`` adds an earlier opened
        walkthrough of the same problem. A student has one active session per
        course, so a second live one needs another ``course_id``."""

        async def _rows(db: AsyncSession) -> _Seeded:
            concept = await factories.make_concept(db, course_id)
            problem = await factories.make_problem(db, concept, quarantined=withdrawn)

            async def _session(status: str, grade: str | None) -> tuple[int, ProblemAttempt]:
                session = await factories.make_session(
                    db,
                    user_id=TEST_USER_ID,
                    course_id=course_id,
                    concept_id=int(concept.id),
                    status=status,
                )
                attempt = await factories.make_attempt(
                    db,
                    session,
                    problem,
                    result=grade,
                    diagnostic_report=factories.graded_report(82) if grade else None,
                )
                await factories.make_message(db, session, attempt_id=int(attempt.id))
                return int(session.id), attempt

            if practised:
                _, earlier = await _session("ended", None)
                await factories.make_stage_row(db, earlier, 1, opened=True)
            session_id, attempt = await _session("active", result)
            if stage is not None:
                await factories.make_stage_row(db, attempt, stage)
            return _Seeded(session_id, int(attempt.id), int(problem.id), int(concept.id))

        return self.run(_rows)

    def call(self, key: str, session_id: int) -> Response:
        route = ROUTES[key]
        return self.client.request(
            route.method,
            route.path.format(session_id=session_id),
            json=route.body,
            headers=_HEADERS,
        )

    def attempts(self, session_id: int) -> int:
        async def _count(db: AsyncSession) -> int:
            query = select(func.count()).where(ProblemAttempt.session_id == session_id)
            return int((await db.execute(query)).scalar_one())

        return self.run(_count)

    def called(self) -> list[str]:
        return [name for name, mock in self.mocks.items() if mock.called]


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    _auth_as(monkeypatch, TEST_USER_ID)
    mocks = _patch_handlers(monkeypatch)
    for module, name in ((apollo_api, "handle_retry"), (next_module, "handle_next")):
        mocks[name] = AsyncMock(return_value={"handler": name})
        monkeypatch.setattr(module, name, mocks[name])

    engine = asyncio.run(factories.create_sqlite_stage_db())
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _db() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None
    app.dependency_overrides[get_turn_session_opener] = lambda: sessions
    yield _Env(app, TestClient(app), sessions, mocks, statement_log(engine))
    asyncio.run(engine.dispose())


@pytest.fixture
def exam_done(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    spy = AsyncMock(return_value={"handler": "handle_exam_done"})
    monkeypatch.setattr(exam_submit, "handle_exam_done", spy)
    return spy


@pytest.fixture
def topup(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    spy = AsyncMock(return_value=False)
    monkeypatch.setattr(topup_hook, "request_topup", spy)
    return spy


def _refused(response: Response, code: str) -> None:
    assert (response.status_code, response.json()["error_code"]) == (409, code)


def _assert_exam_submit(env: _Env, exam_done: AsyncMock, seeded: _Seeded) -> None:
    """Done on a live Exam session is dispatched, never run as Teach Apollo."""
    exam_done.reset_mock()
    response = env.call("done", seeded.session_id)

    assert (response.status_code, response.json()) == (200, {"handler": "handle_exam_done"})
    exam_done.assert_awaited_once()
    assert exam_done.await_args is not None
    (db,), kwargs = exam_done.await_args
    assert isinstance(db, AsyncSession)
    ctx = kwargs.pop("ctx")
    assert kwargs == {"neo": None, "session_id": seeded.session_id, "user_id": TEST_USER_ID}
    assert isinstance(ctx, StageContext)
    assert (ctx.stage, ctx.attempt_id) == (5, seeded.attempt_id)
    env.mocks["handle_done"].assert_not_called()


@pytest.mark.parametrize(
    ("key", "stage"),
    [(key, stage) for key in _TEACH_ROUTES for stage in (1, 2, 3, 5)]
    + [("done", stage) for stage in (1, 2, 3)],
)
def test_every_teach_route_refuses_stage(env: _Env, key: str, stage: int) -> None:
    seeded = env.seed(stage)

    _refused(env.call(key, seeded.session_id), "wrong_stage_route")

    assert env.called() == []
    assert env.attempts(seeded.session_id) == 1


def test_done_on_an_exam_session_goes_only_to_handle_exam_done(
    env: _Env, exam_done: AsyncMock
) -> None:
    _assert_exam_submit(env, exam_done, env.seed(5))


def test_live_stage_sessions_stay_refused_when_course_list_is_emptied(
    env: _Env, monkeypatch: pytest.MonkeyPatch, exam_done: AsyncMock
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "")
    practice, exam = env.seed(1), env.seed(5, course_id=TEST_SPACE_ID + 1)

    for key in ("chat", "chat_stream", "retry", "next", "restart_problem"):
        for seeded in (practice, exam):
            _refused(env.call(key, seeded.session_id), "wrong_stage_route")
    _refused(env.call("done", practice.session_id), "wrong_stage_route")
    exam_done.assert_not_awaited()
    assert env.called() == []
    _assert_exam_submit(env, exam_done, exam)


@pytest.mark.parametrize("key", ["retry", "restart_problem", "chat", "chat_stream"])
def test_retry_after_practice_is_refused(env: _Env, key: str) -> None:
    seeded = env.seed(None, result="graded", practised=True)

    _refused(env.call(key, seeded.session_id), "problem_already_practiced")

    assert env.called() == []
    assert env.attempts(seeded.session_id) == 1


def test_done_on_inflight_stage4_after_practice_is_refused(env: _Env) -> None:
    seeded = env.seed(None, practised=True)

    _refused(env.call("done", seeded.session_id), "problem_already_practiced")

    env.mocks["handle_done"].assert_not_called()


@pytest.mark.parametrize("key", ["chat", "chat_stream", "done"])
def test_graded_work_on_a_withdrawn_problem_is_refused(env: _Env, key: str) -> None:
    seeded = env.seed(None, withdrawn=True)

    _refused(env.call(key, seeded.session_id), "problem_withdrawn")

    assert env.called() == []


@pytest.mark.parametrize(
    ("key", "practised", "withdrawn"),
    [
        ("retry", False, True),
        ("restart_problem", False, True),
        ("next", True, True),
        *[(key, True, True) for key in _KG_ROUTES],
    ],
)
def test_routes_that_are_not_graded_work_stay_open(
    env: _Env, key: str, practised: bool, withdrawn: bool
) -> None:
    seeded = env.seed(None, practised=practised, withdrawn=withdrawn)

    assert env.call(key, seeded.session_id).status_code == 200
    assert len(env.called()) == 1


@pytest.mark.parametrize("withdrawn", [False, True])
def test_stored_grade_replay_survives_later_practice(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock, withdrawn: bool
) -> None:
    """A withdrawn problem would be a 500 inside ``handle_done``."""
    monkeypatch.setattr(apollo_api, "handle_done", handle_done)
    seeded = env.seed(None, result="graded", practised=True, withdrawn=withdrawn)

    response = env.call("done", seeded.session_id)

    assert response.status_code == 200
    assert response.json()["already_graded"] is True
    assert response.json()["rubric"]["overall"]["score"] == 82
    assert env.attempts(seeded.session_id) == 1


def test_stage4_done_calls_handle_done_with_todays_exact_kwargs(env: _Env) -> None:
    seeded = env.seed(None)

    assert env.call("done", seeded.session_id).json() == {"handler": "handle_done"}

    env.mocks["handle_done"].assert_awaited_once()
    args, kwargs = env.mocks["handle_done"].await_args
    assert args == ()
    assert sorted(kwargs) == ["db", "neo", "session_id"]
    assert (kwargs["neo"], kwargs["session_id"]) == (None, seeded.session_id)


@pytest.mark.parametrize("key", [*_TEACH_ROUTES, "done", "end"])
def test_latch_on_stage4_session_adds_only_the_protective_reads(
    key: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _create_with_stage_tables(sync_conn: Any) -> None:
        _sqlite_create_all(sync_conn)
        Base.metadata.create_all(sync_conn, tables=factories.STAGE_TABLES)

    monkeypatch.setattr(_off_baseline, "_sqlite_create_all", _create_with_stage_tables)
    with monkeypatch.context() as patch:
        off = _record_route(ROUTES[key], patch)
    with monkeypatch.context() as patch:
        patch.setenv("APOLLO_STAGES_TABLES_READY", "1")
        on = _record_route(ROUTES[key], patch)

    # The guard; next also reads the practised problems that its selection skips.
    extra = {"end": 0, "next": 2}.get(key, 1)
    assert len(on["statements"]) == len(off["statements"]) + extra
    assert (on["status"], on["body"]) == (off["status"], off["body"])
    assert on["handler_calls"] == off["handler_calls"]


@pytest.mark.parametrize("stage", [None, 5])
def test_topup_is_requested_after_a_submit_on_a_course_that_is_on(
    env: _Env,
    monkeypatch: pytest.MonkeyPatch,
    exam_done: AsyncMock,
    topup: AsyncMock,
    stage: int | None,
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    seeded = env.seed(stage)

    assert env.call("done", seeded.session_id).status_code == 200

    topup.assert_awaited_once_with(
        course_id=TEST_SPACE_ID,
        concept_id=seeded.concept_id,
        difficulty="intro",
        user_id=TEST_USER_ID,
    )


def test_no_topup_when_the_course_is_off_or_the_submit_is_refused(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock
) -> None:
    env.call("done", env.seed(None, course_id=TEST_SPACE_ID + 1).session_id)
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    _refused(env.call("done", env.seed(1).session_id), "wrong_stage_route")

    topup.assert_not_awaited()


def test_topup_failure_never_changes_the_done_response(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    topup.side_effect = RuntimeError("queue down")

    response = env.call("done", env.seed(None).session_id)

    assert (response.status_code, response.json()) == (200, {"handler": "handle_done"})
    topup.assert_awaited_once()


@pytest.mark.parametrize("stage", [None, 5])
def test_a_grading_failure_is_a_503_with_its_error_code(
    env: _Env, exam_done: AsyncMock, stage: int | None
) -> None:
    """Rule 19: no grade is made up, for Teach Apollo or the Exam."""
    failure = CoverageGradingError(stage="adjudication", last_error="timeout")
    env.mocks["handle_done"].side_effect = exam_done.side_effect = failure

    response = env.call("done", env.seed(stage).session_id)

    body = response.json()
    assert (response.status_code, body["error_code"]) == (503, "coverage_grading_failed")
    assert body["stage"] == "adjudication"
    assert "rubric" not in body


@pytest.mark.parametrize("stage", [1, 2, 3, 5])
def test_end_and_snapshot_are_allowed_for_every_stage(env: _Env, stage: int) -> None:
    seeded = env.seed(stage)

    assert env.call("snapshot_active", seeded.session_id).status_code == 200
    assert env.call("end", seeded.session_id).status_code == 200


def _session_routes() -> list[tuple[str, str]]:
    """Every session route, including whatever the stage routers add later."""
    return [
        (method, route.path)
        for route in apollo_api.router.routes
        if isinstance(route, APIRoute)
        and any(part in route.path for part in ("{session_id}", "/practice/", "/exam/"))
        for method in sorted(route.methods)
    ]


def test_stage_routes_404_non_owner_403_non_member(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    @env.app.post("/probe/{session_id}")
    async def _probe(
        session_id: int,
        db: AsyncSession = Depends(get_db_session),
        auth: AuthContext = Depends(deps.require_session_owner),
    ) -> None:
        await require_stage_session(db, session_id=session_id, stages=(1,), write=True)

    seeded = env.seed(1)
    routes = [*_session_routes(), ("POST", "/probe/{session_id}")]
    # Today's eleven paths, the snapshot and the probe: none may drop out unnoticed.
    assert len(routes) >= 13
    monkeypatch.delenv("AUTO_ENROLL_STUDENT_MEMBERSHIP", raising=False)

    def _statuses() -> dict[tuple[str, str], int]:
        return {
            (method, path): env.client.request(
                method,
                re.sub(r"\{[^}]+\}", "n1", path.replace("{session_id}", str(seeded.session_id))),
                headers=_HEADERS,
            ).status_code
            for method, path in routes
        }

    _auth_as(monkeypatch, TEST_USER_ID_2)
    assert _statuses() == dict.fromkeys(routes, 404)

    _auth_as(monkeypatch, TEST_USER_ID)
    monkeypatch.setattr(deps, "has_membership", AsyncMock(return_value=False))
    assert _statuses() == dict.fromkeys(routes, 403)
    assert env.called() == []

    async def _status(db: AsyncSession) -> str:
        return str((await db.get_one(TutoringSession, seeded.session_id)).status)

    assert env.run(_status) == "active"
    _assert_stage_start_is_members_only(env, monkeypatch, seeded)
    _assert_picker_is_members_only(env, monkeypatch, seeded)


def _assert_stage_start_is_members_only(
    env: _Env, monkeypatch: pytest.MonkeyPatch, seeded: _Seeded
) -> None:
    """Starting a stage session on a listed course (no session id to own yet)."""
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    monkeypatch.setattr(practice, "SERVED_STAGES", (1,))
    monkeypatch.setattr(exam_stages, "SERVED_STAGES", ())

    async def _script(db: AsyncSession) -> None:
        await factories.make_usable_script(db, await db.get_one(Problem, seeded.problem_id))

    async def _written(db: AsyncSession) -> list[int]:
        return [
            int(await db.scalar(select(func.count()).select_from(model)) or 0)
            for model in (TutoringSession, ProblemAttempt, StageAttempt)
        ]

    env.run(_script)
    before = env.run(_written)
    body = {
        "search_space_id": TEST_SPACE_ID,
        "concept_id": seeded.concept_id,
        "difficulty": "intro",
        "problem_id": "p01",
        "stage": 1,
    }

    refused = env.client.post("/apollo/sessions", json=body, headers=_HEADERS)

    assert refused.status_code == 403
    assert env.run(_written) == before
    # The same request from a member starts, so membership alone refused it.
    monkeypatch.setattr(deps, "has_membership", AsyncMock(return_value=True))
    started = env.client.post("/apollo/sessions", json=body, headers=_HEADERS)
    assert (started.status_code, started.json()["stage"]) == (200, 1)
    assert env.run(_written) == [count + 1 for count in before]


def _assert_picker_is_members_only(
    env: _Env, monkeypatch: pytest.MonkeyPatch, seeded: _Seeded
) -> None:
    """The stage block of the picker, on the course listed above."""

    def _listing() -> Response:
        return env.client.get(
            "/apollo/problems",
            params={"search_space_id": TEST_SPACE_ID, "concept_id": seeded.concept_id},
            headers=_HEADERS,
        )

    monkeypatch.setattr(deps, "has_membership", AsyncMock(return_value=False))
    refused = _listing()

    assert refused.status_code == 403
    assert "stages" not in refused.json()
    monkeypatch.setattr(deps, "has_membership", AsyncMock(return_value=True))
    assert "stages" in _listing().json()
