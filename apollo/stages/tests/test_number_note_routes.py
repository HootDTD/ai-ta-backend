"""Rule 18, the note half, on the Done route: read once, stored, never a grade change.

The real ``handle_done`` runs with its grader calls replaced; the number reader
is a fake ``call_structured``.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, TypeVar
from unittest.mock import AsyncMock

import pytest
from fastapi import FastAPI
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

import apollo.api as apollo_api
from apollo.agent import structured_llm
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import Problem, ProblemAttempt
from apollo.persistence.stage_models import StageAttempt
from apollo.stages import topup_hook
from apollo.stages.exam import submit as exam_submit
from apollo.stages.exam.message import MAX_ATTEMPT_CHARS
from apollo.stages.model import EXAM, TEACH_APOLLO
from apollo.stages.number_note import NOTE_KEY, with_number_note
from apollo.stages.tests import factories
from apollo.stages.tests._off_baseline import _statement_log as statement_log
from apollo.stages.tests.test_script_eval import _load, _run, _stored
from apollo.tests.test_api_browse import _auth_as
from config import models
from database.session import get_db_session
from tests.database.test_apollo_exam_done_postgres import _grading_patches, _Student

_HEADERS = {"Authorization": "Bearer tok"}
_ANSWER = "P2 = 206 kPa"
# What Done reports for a grade made on reasoning.
_ON_REASONING = {"grading_provenance": {"reasoning_rule": {"enabled": True}}}
_NOTE = (
    "Your final value, P2 = 206 kPa, is not right. "
    'Look again at the step "Pressure at the narrow section". '
    "This check did not change your grade."
)

_T = TypeVar("_T")


def _script_json(**changes: Any) -> dict[str, Any]:
    script = _stored(_run(*_load("fluid_bernoulli_01")))
    return script.model_copy(update=changes).model_dump(mode="json")


class _Reader:
    """``call_structured`` as the number reader sees it."""

    def __init__(self) -> None:
        self.calls = 0
        self.error: Exception | None = None
        self.delay_s = 0.0

    def __call__(self, **_kwargs: Any) -> structured_llm.StructuredResult:
        self.calls += 1
        time.sleep(self.delay_s)
        if self.error is not None:
            raise self.error
        data = {"found": True, "number": "206", "unit": "kPa", "quote": _ANSWER, "earlier": []}
        usage = structured_llm.LLMUsage("fake", "low", 0, 0, 0, 0, Decimal(0), 0, "stop")
        return structured_llm.StructuredResult(data=data, raw=json.dumps(data), usage=usage)


@pytest.fixture
def reader(monkeypatch: pytest.MonkeyPatch) -> _Reader:
    fake = _Reader()
    monkeypatch.setattr(structured_llm, "call_structured", fake)
    return fake


@dataclass(frozen=True)
class _Seeded:
    session_id: int
    attempt_id: int
    problem_id: int
    concept_id: int


async def _seed(
    db: AsyncSession,
    stage: int,
    *,
    script: dict[str, Any] | None,
    content: str | None = _ANSWER,
    report: dict[str, Any] | None = None,
) -> _Seeded:
    """An attempt at ``stage``: live, or graded with ``report`` stored.

    ``script`` of ``None`` means no script row.
    """
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    problem = await factories.make_problem(db, concept)
    if script is not None:
        row = await factories.make_usable_script(db, problem)
        row.script = script  # type: ignore[assignment]  # untyped column
    session = await factories.make_session(
        db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, concept_id=int(concept.id)
    )
    attempt = await factories.make_attempt(
        db, session, problem, result="graded" if report else None, diagnostic_report=report
    )
    if stage == EXAM:
        await factories.make_stage_row(db, attempt, EXAM)
    if content is not None:
        await factories.make_message(db, session, content=content, attempt_id=int(attempt.id))
    await db.commit()
    return _Seeded(int(session.id), int(attempt.id), int(problem.id), int(concept.id))


async def _note_column(db: AsyncSession, stage: int, attempt_id: int) -> Any:
    if stage == EXAM:
        return await db.scalar(
            select(StageAttempt.report).where(StageAttempt.attempt_id == attempt_id)
        )
    return await db.scalar(
        select(ProblemAttempt.diagnostic_report).where(ProblemAttempt.id == attempt_id)
    )


@dataclass
class _Env:
    client: TestClient
    sessions: async_sessionmaker[AsyncSession]
    statements: list[list[object]]
    # One entry per grader run: its payload, what it left stored, statements so far.
    graded: list[tuple[dict[str, Any], Any, int]]

    def run(self, work: Callable[[AsyncSession], Awaitable[_T]]) -> _T:
        async def _go() -> _T:
            async with self.sessions() as db:
                result = await work(db)
                await db.commit()
                return result

        return asyncio.run(_go())

    def seed(self, stage: int, **kwargs: Any) -> _Seeded:
        kwargs.setdefault("script", _script_json())
        return self.run(lambda db: _seed(db, stage, **kwargs))

    def done(self, seeded: _Seeded) -> dict[str, Any]:
        with _grading_patches(
            _Student(TEST_USER_ID, TEST_SPACE_ID, seeded.concept_id, seeded.problem_id)
        ):
            response = self.client.post(
                f"/apollo/sessions/{seeded.session_id}/done", headers=_HEADERS
            )
        assert response.status_code == 200, response.text
        body: dict[str, Any] = response.json()
        return body

    def column(self, stage: int, seeded: _Seeded) -> Any:
        return self.run(lambda db: _note_column(db, stage, seeded.attempt_id))


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> Iterator[_Env]:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_REASONING_GRADING_COURSE_IDS", str(TEST_SPACE_ID))
    _auth_as(monkeypatch, TEST_USER_ID)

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
    statements = statement_log(engine)
    graded: list[tuple[dict[str, Any], Any, int]] = []

    for module in (apollo_api, exam_submit):
        real = module.handle_done

        async def _spy(*, _real: Any = real, **kwargs: Any) -> dict[str, Any]:
            payload: dict[str, Any] = await _real(**kwargs)
            stored = await kwargs["db"].scalar(
                select(ProblemAttempt.diagnostic_report).where(
                    ProblemAttempt.session_id == kwargs["session_id"]
                )
            )
            graded.append((payload, stored, len(statements)))
            return payload

        monkeypatch.setattr(module, "handle_done", _spy)

    yield _Env(TestClient(app), sessions, statements, graded)
    asyncio.run(engine.dispose())


def _same_json(left: object, right: object) -> bool:
    return json.dumps(left) == json.dumps(jsonable_encoder(right))


def _without_note(value: dict[str, Any]) -> dict[str, Any]:
    return {key: item for key, item in value.items() if key != NOTE_KEY}


@pytest.mark.parametrize("stage", [TEACH_APOLLO, EXAM])
def test_number_note_never_changes_the_grade(env: _Env, reader: _Reader, stage: int) -> None:
    """Rule 18: the note is added beside the grade; nothing graded or stored moves."""
    seeded = env.seed(stage)

    body = env.done(seeded)

    [(payload, diagnostic_report, _)] = env.graded
    assert body[NOTE_KEY] == _NOTE
    assert _same_json(_without_note(body), payload)
    stored = env.column(stage, seeded)
    assert stored[NOTE_KEY] == _NOTE
    if stage == EXAM:
        kept = {key: payload[key] for key in exam_submit.REPORT_KEYS if key in payload}
        assert _same_json(_without_note(stored), kept)
    else:
        assert _same_json(_without_note(stored), diagnostic_report)


@pytest.mark.parametrize("stage", [TEACH_APOLLO, EXAM])
def test_first_response_replay_and_snapshot_agree_with_one_call(
    env: _Env, reader: _Reader, stage: int
) -> None:
    """One model call per attempt; every later read serves the stored string."""
    seeded = env.seed(stage)

    first = env.done(seeded)
    replay = env.done(seeded)

    assert replay["already_graded"] is True
    assert [first[NOTE_KEY], replay[NOTE_KEY]] == [_NOTE, _NOTE]
    if stage == EXAM:
        response = env.client.get(f"/apollo/sessions/{seeded.session_id}", headers=_HEADERS)
        assert response.json()["report"][NOTE_KEY] == _NOTE
    else:

        async def _withdraw(db: AsyncSession) -> None:
            problem = await db.get(Problem, seeded.problem_id)
            assert problem is not None
            problem.quarantined_at = datetime.now(UTC)  # type: ignore[assignment]

        env.run(_withdraw)
        assert env.done(seeded)[NOTE_KEY] == _NOTE
    assert reader.calls == 1


def test_real_replay_serves_the_stored_note_and_writes_nothing(env: _Env, reader: _Reader) -> None:
    """An attempt graded earlier: ``handle_done`` replays it and the column is only read."""
    report = {**factories.graded_report(70), NOTE_KEY: _NOTE}
    seeded = env.seed(TEACH_APOLLO, report=report)
    env.statements.clear()

    body = env.done(seeded)

    assert (body["already_graded"], body[NOTE_KEY]) == (True, _NOTE)
    assert {verb for verb, _ in env.statements} == {"SELECT"}
    assert env.column(TEACH_APOLLO, seeded) == report
    assert reader.calls == 0


def test_latch_off_done_is_unchanged(
    env: _Env, reader: _Reader, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = env.seed(TEACH_APOLLO)
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY")

    body = env.done(seeded)

    [(payload, diagnostic_report, statements_at_grade)] = env.graded
    assert _same_json(body, payload)
    # Nothing ran after the grader's own statements and the spy's read.
    assert len(env.statements) == statements_at_grade
    assert env.column(TEACH_APOLLO, seeded) == diagnostic_report
    assert reader.calls == 0


@pytest.mark.parametrize(
    ("latch", "reasoning", "script", "content"),
    [
        (False, True, "usable", _ANSWER),
        (True, False, "usable", _ANSWER),
        (True, True, None, _ANSWER),
        (True, True, "empty", _ANSWER),
        (True, True, "conceptual", _ANSWER),
        (True, True, "usable", None),
        (True, True, "usable", _ANSWER + " " * MAX_ATTEMPT_CHARS),
    ],
    ids=[
        "latch-off",
        "not-graded-on-reasoning",
        "no-script",
        "empty-script",
        "conceptual-script",
        "no-student-text",
        "text-over-the-limit",
    ],
)
async def test_no_call_and_same_payload_when_the_note_does_not_apply(
    monkeypatch: pytest.MonkeyPatch,
    reader: _Reader,
    latch: bool,
    reasoning: bool,
    script: str | None,
    content: str | None,
) -> None:
    if latch:
        monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    else:
        monkeypatch.delenv("APOLLO_STAGES_TABLES_READY", raising=False)
    stored_script = {
        "usable": _script_json(),
        "empty": {},
        "conceptual": _script_json(kind="conceptual"),
        None: None,
    }[script]
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        seeded = await _seed(db, TEACH_APOLLO, script=stored_script, content=content)
        transcript = [] if content is None else [{"role": "student", "content": content}]
        payload = {
            "transcript": [*transcript, {"role": "apollo", "content": "And then?"}],
            **(_ON_REASONING if reasoning else {}),
        }

        out = await with_number_note(
            db,
            payload,
            stage=TEACH_APOLLO,
            attempt_id=seeded.attempt_id,
            problem_id=seeded.problem_id,
        )

        assert out is payload
        assert reader.calls == 0
        assert not await _note_column(db, TEACH_APOLLO, seeded.attempt_id)
    await engine.dispose()


@pytest.mark.parametrize("failure", ["llm-error", "too-slow", "invalid-script"])
def test_a_failed_read_never_fails_done(
    env: _Env,
    reader: _Reader,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    failure: str,
) -> None:
    """The grade is committed: a failed note leaves the response as the grader made it."""
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    topup = AsyncMock(return_value=False)
    monkeypatch.setattr(topup_hook, "request_topup", topup)
    script = _script_json()
    if failure == "llm-error":
        reader.error = structured_llm.StructuredLLMError("transport", detail=_ANSWER)
    elif failure == "too-slow":
        model, effort, tokens, _ = models.STAGE_CALLS["number_reader"]
        monkeypatch.setitem(models.STAGE_CALLS, "number_reader", (model, effort, tokens, 0.05))
        reader.delay_s = 0.5
    else:
        script = {"version": 1, "route": _ANSWER}
    seeded = env.seed(TEACH_APOLLO, script=script)

    with caplog.at_level(logging.INFO):
        body = env.done(seeded)

    [(payload, diagnostic_report, _)] = env.graded
    assert _same_json(body, payload)
    [line] = [r for r in caplog.records if "apollo_number_note" in r.getMessage()]
    assert line.getMessage().startswith("apollo_number_note_failed ")
    assert "206" not in line.getMessage() and line.exc_info is None
    assert env.column(TEACH_APOLLO, seeded) == diagnostic_report
    topup.assert_awaited_once()

    calls = reader.calls
    assert NOTE_KEY not in env.done(seeded)
    assert reader.calls == calls


async def test_no_transaction_is_open_during_the_model_call(
    monkeypatch: pytest.MonkeyPatch, reader: _Reader
) -> None:
    """A slow model call must not hold a database connection in a transaction."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        seeded = await _seed(db, TEACH_APOLLO, script=_script_json())
        open_at_call: list[bool] = []

        def _call(**kwargs: Any) -> structured_llm.StructuredResult:
            open_at_call.append(db.in_transaction())
            return reader(**kwargs)

        monkeypatch.setattr(structured_llm, "call_structured", _call)

        await with_number_note(
            db,
            {"transcript": [{"role": "student", "content": _ANSWER}], **_ON_REASONING},
            stage=TEACH_APOLLO,
            attempt_id=seeded.attempt_id,
            problem_id=seeded.problem_id,
        )

        assert open_at_call == [False]
    await engine.dispose()


@pytest.mark.parametrize("stage", [TEACH_APOLLO, EXAM])
async def test_a_note_that_no_row_took_is_not_shown(
    monkeypatch: pytest.MonkeyPatch,
    reader: _Reader,
    caplog: pytest.LogCaptureFixture,
    stage: int,
) -> None:
    """An update that matches no row (row security hides one this way) is a failure."""
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        seeded = await _seed(db, stage, script=_script_json())
        payload = {"transcript": [{"role": "student", "content": _ANSWER}], **_ON_REASONING}

        out = await with_number_note(
            db,
            payload,
            stage=stage,
            attempt_id=seeded.attempt_id + 1,
            problem_id=seeded.problem_id,
        )

        assert out is payload
        assert reader.calls == 1
        assert "apollo_number_note_failed" in caplog.text and "RuntimeError" in caplog.text
    await engine.dispose()
