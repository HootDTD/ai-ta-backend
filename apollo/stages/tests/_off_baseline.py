"""Records what the Apollo routes and teacher readers do with the stages latch off.

``off_baseline.json`` was recorded before module A edited any source file, so
"off = today" is checked against the old code and not against itself. Per route
it holds the status, the JSON body, the arguments each patched handler received
and the ordered ``[verb, tables]`` of every SQL statement. Rendered ORM SQL is
never stored (SQLAlchemy is unpinned); the teacher readers' literal ``text()``
queries are stored in full.

Only the pre-stage tables are created, so touching a stage table fails too.

To recapture: check out the ``base_commit`` recorded in the JSON in a scratch
worktree, add only this file and ``test_off_equals_today.py``, run
``APOLLO_STAGES_CAPTURE_BASELINE=1 pytest apollo/stages/tests/test_off_equals_today.py
-k capture``, and commit the resulting JSON alone. Never recapture on a tree that
has module A's changes: that records the change as its own baseline.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import pytest
import sqlalchemy
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from sqlalchemy import Table, event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.sql.elements import TextClause

import apollo.api as apollo_api
import apollo.handlers.restart_problem as restart_problem_module
import apollo.hoot_bridge.session_init as session_init
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.handlers.chat_stream import get_turn_session_opener
from apollo.persistence.models import ProblemAttempt, TutoringMessage, TutoringSession
from apollo.projections import performance, performance_insights
from apollo.tests.test_api_browse import _auth_as, _seed_curriculum, _sqlite_create_all
from database.models import Base
from database.session import get_db_session

BASELINE_PATH = Path(__file__).with_name("off_baseline.json")

_TIMESTAMP = re.compile(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")
_IGNORED_VERBS = {"SAVEPOINT", "RELEASE", "ROLLBACK", "PRAGMA"}
_WHEN = datetime(2026, 1, 1, tzinfo=UTC)

Record = dict[str, Any]


@dataclass(frozen=True)
class _Route:
    method: str
    path: str
    body: dict[str, Any] | None = None
    status: str = "active"
    result: str | None = None


_SESSION = "/apollo/sessions/{session_id}"
_KG = _SESSION + "/kg/n1"
_START = {"search_space_id": TEST_SPACE_ID, "difficulty": "intro"}

ROUTES: dict[str, _Route] = {
    "start_explicit": _Route(
        "POST", "/apollo/sessions", {**_START, "concept_id": "{concept_id}", "problem_id": "p2"}
    ),
    "start_selected": _Route("POST", "/apollo/sessions", {**_START, "concept_id": "{concept_id}"}),
    "start_from_hoot": _Route(
        "POST",
        "/apollo/sessions/from_hoot",
        {"search_space_id": TEST_SPACE_ID, "hoot_transcript": "Why does F = ma?"},
    ),
    "list_problems": _Route(
        "GET", f"/apollo/problems?search_space_id={TEST_SPACE_ID}&concept_id={{concept_id}}"
    ),
    "snapshot_active": _Route("GET", _SESSION),
    "snapshot_ended": _Route("GET", _SESSION, status="ended"),
    "chat": _Route("POST", _SESSION + "/chat", {"message": "force is mass times acceleration"}),
    "chat_stream": _Route(
        "POST", _SESSION + "/chat/stream", {"message": "force is mass times acceleration"}
    ),
    "done": _Route("POST", _SESSION + "/done"),
    "retry": _Route("POST", _SESSION + "/retry", result="graded"),
    "next": _Route("POST", _SESSION + "/next", {"difficulty": "intro"}),
    "restart_problem": _Route("POST", _SESSION + "/restart_problem"),
    "end": _Route("POST", _SESSION + "/end"),
    "kg_challenge": _Route("POST", _KG + "/challenge", {"reason": "I did say that"}),
    "kg_paraphrase": _Route("POST", _KG + "/paraphrase", {"surface_form": "F = m a"}),
    "kg_skip": _Route("POST", _KG + "/skip"),
    "kg_trace": _Route("GET", _KG + "/trace"),
}

READERS: dict[str, Callable[[AsyncSession], Awaitable[object]]] = {
    "attempt_totals": lambda db: performance._attempt_totals(db, search_space_id=TEST_SPACE_ID),
    "activity_by_day": lambda db: performance._activity_by_day(db, search_space_id=TEST_SPACE_ID),
    "concept_rollup": lambda db: performance._concept_rollup(db, search_space_id=TEST_SPACE_ID),
    "engagement": lambda db: performance_insights.load_engagement(
        db, search_space_id=TEST_SPACE_ID
    ),
    "problem_aggregates": lambda db: performance_insights.load_problem_aggregates(
        db, search_space_id=TEST_SPACE_ID, score_expr=performance._SCORE_EXPR
    ),
}

KEYS = [*ROUTES, *READERS]


async def _seed(sessions: async_sessionmaker[AsyncSession], route: _Route) -> tuple[int, int]:
    """One earlier graded attempt on p1 and one current session on p1 with a
    short transcript. Returns (concept_id, current session_id)."""
    concept_id, _ = await _seed_curriculum(sessions, n_teachable=3)
    async with sessions() as db:
        # _seed_curriculum inserts p1..p3 first, so their database ids are 1..3.
        current_problem = 1
        earlier = TutoringSession(
            user_id=TEST_USER_ID,
            search_space_id=TEST_SPACE_ID,
            concept_id=concept_id,
            status="ended",
            phase="REPORT",
            current_problem_id=current_problem,
        )
        current = TutoringSession(
            user_id=TEST_USER_ID,
            search_space_id=TEST_SPACE_ID,
            concept_id=concept_id,
            status=route.status,
            phase="TEACHING",
            current_problem_id=current_problem,
        )
        db.add_all([earlier, current])
        await db.flush()
        overall = {"score": 82, "letter": "B"}
        attempts = [
            ProblemAttempt(
                session_id=session.id,
                course_id=TEST_SPACE_ID,
                user_id=TEST_USER_ID,
                problem_id=current_problem,
                difficulty="intro",
                result=result,
                diagnostic_report=report,
                created_at=_WHEN,
            )
            for session, result, report in (
                (earlier, "graded", {"served_overall": overall, "narrative": "Good start."}),
                (current, route.result, None),
            )
        ]
        db.add_all(attempts)
        await db.flush()
        aside = {"intent": "reference_aside", "aside": {"citations": [], "in_scope": True}}
        db.add_all(
            TutoringMessage(  # type: ignore[no-untyped-call]  # its __init__ is unannotated
                session_id=current.id,
                attempt_id=attempts[1].id,
                course_id=TEST_SPACE_ID,
                role=role,
                content=content,
                turn_index=index,
                message_metadata=metadata,
            )
            for index, (role, content, metadata) in enumerate(
                (
                    ("student", "force is mass times acceleration", {}),
                    ("apollo", "Why is that?", {}),
                    ("apollo", "See the second law.", aside),
                )
            )
        )
        await db.commit()
        return concept_id, int(current.id)


def _plain(value: object) -> object:
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    return f"<{type(value).__name__}>"


def _without_timestamps(value: object) -> object:
    if isinstance(value, dict):
        return {key: _without_timestamps(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_without_timestamps(item) for item in value]
    if isinstance(value, str) and _TIMESTAMP.match(value):
        return "<timestamp>"
    return value


def _patch_handlers(monkeypatch: pytest.MonkeyPatch) -> dict[str, MagicMock]:
    """Replace the handlers whose routes module A edits but whose bodies it does not."""

    async def _one_event(**_kwargs: object) -> AsyncIterator[str]:
        yield "event: done\ndata: {}\n\n"

    mocks: dict[str, MagicMock] = {"stream_chat_turn": MagicMock(side_effect=_one_event)}
    for name in (
        "handle_chat",
        "handle_done",
        "handle_challenge",
        "handle_paraphrase",
        "handle_skip",
        "handle_get_trace",
    ):
        mocks[name] = AsyncMock(return_value={"handler": name})
    for name, mock in mocks.items():
        monkeypatch.setattr(apollo_api, name, mock)
    restart = AsyncMock(return_value={"handler": "handle_restart_problem"})
    monkeypatch.setattr(restart_problem_module, "handle_restart_problem", restart)
    mocks["handle_restart_problem"] = restart
    return mocks


def _statement_log(engine: AsyncEngine) -> list[list[object]]:
    log: list[list[object]] = []

    def _record(conn: object, cursor: object, statement: str, *_args: object) -> None:
        verb = statement.split(None, 1)[0].upper()
        if verb in _IGNORED_VERBS:
            return
        tables = {table.name for table in Base.metadata.tables.values()}
        log.append([verb, sorted(tables.intersection(re.findall(r"\w+", statement)))])

    event.listen(engine.sync_engine, "before_cursor_execute", _record)
    return log


def _record_route(route: _Route, monkeypatch: pytest.MonkeyPatch) -> Record:
    # Pinned so the recording does not depend on the machine's environment.
    monkeypatch.setenv("APOLLO_SESSION_PERSONALIZATION_ENABLED", "1")
    _auth_as(monkeypatch, TEST_USER_ID)
    mocks = _patch_handlers(monkeypatch)

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)

    async def _bootstrap() -> tuple[int, int]:
        async with engine.begin() as conn:
            await conn.run_sync(_sqlite_create_all)
            await conn.run_sync(
                Base.metadata.create_all, tables=[cast(Table, TutoringMessage.__table__)]
            )
        return await _seed(sessions, route)

    concept_id, session_id = asyncio.run(_bootstrap())
    monkeypatch.setattr(session_init, "infer_concept_id", lambda **_kwargs: concept_id)

    async def _db() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            yield db

    app = FastAPI()
    app.include_router(apollo_api.router)
    apollo_api.register_exception_handlers(app)
    app.dependency_overrides[get_db_session] = _db
    app.dependency_overrides[apollo_api.get_neo4j_client] = lambda: None
    app.dependency_overrides[get_turn_session_opener] = lambda: sessions

    body = route.body
    if body and body.get("concept_id") == "{concept_id}":
        body = {**body, "concept_id": concept_id}
    statements = _statement_log(engine)
    response = TestClient(app).request(
        route.method,
        route.path.format(session_id=session_id, concept_id=concept_id),
        json=body,
        headers={"Authorization": "Bearer tok"},
    )
    asyncio.run(engine.dispose())

    is_json = response.headers["content-type"].startswith("application/json")
    return {
        "status": response.status_code,
        "body": _without_timestamps(response.json() if is_json else response.text),
        "handler_calls": [
            [name, [_plain(a) for a in call.args], {k: _plain(v) for k, v in call.kwargs.items()}]
            for name, mock in mocks.items()
            for call in mock.call_args_list
        ],
        "statements": statements,
    }


class _EmptyResult:
    def mappings(self) -> _EmptyResult:
        return self

    def all(self) -> list[object]:
        return []


class _TextCapture:
    def __init__(self) -> None:
        self.sql: list[str] = []

    async def execute(self, statement: TextClause, params: object = None) -> _EmptyResult:
        self.sql.append(statement.text)
        return _EmptyResult()


def record(key: str, monkeypatch: pytest.MonkeyPatch) -> Record:
    if key in ROUTES:
        return _record_route(ROUTES[key], monkeypatch)
    db = _TextCapture()
    asyncio.run(READERS[key](cast(AsyncSession, db)))  # type: ignore[arg-type]  # a coroutine
    return {"sql": db.sql}


def load_baseline() -> dict[str, Any]:
    return cast("dict[str, Any]", json.loads(BASELINE_PATH.read_text()))


def capture(monkeypatch: pytest.MonkeyPatch) -> None:
    records: dict[str, Record] = {}
    for key in KEYS:
        with monkeypatch.context() as patch:
            records[key] = record(key, patch)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=BASELINE_PATH.parent,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    baseline = {
        "sqlalchemy_version": sqlalchemy.__version__,
        "base_commit": head,
        "records": records,
    }
    BASELINE_PATH.write_text(json.dumps(baseline, indent=1, sort_keys=True) + "\n")
