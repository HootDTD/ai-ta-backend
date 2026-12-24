"""Rule 1 for the two existing functions module E edited: the top-up hook and the
upload worker's ``main``. Off, each does what it did before authoring existed."""

from __future__ import annotations

from typing import Any, NoReturn

import pytest

import teacher_upload_worker
from apollo.stages import topup_hook
from config.settings import APOLLO_STAGES_ENV_NAMES

_TABLES_READY, _COURSES, _AUTHORING = APOLLO_STAGES_ENV_NAMES[:3]
_LISTED = {_COURSES: "4", _AUTHORING: "4"}


@pytest.mark.parametrize(
    "env",
    [
        {},
        _LISTED,
        {_TABLES_READY: "1", _COURSES: "4"},
        {_TABLES_READY: "1", _AUTHORING: "4"},
        {_TABLES_READY: "1", _COURSES: "4", _AUTHORING: "5"},
    ],
    ids=["nothing set", "latch off", "authoring off", "course not on stages", "other course"],
)
async def test_request_topup_off_runs_no_statement_and_returns_false(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    opened: list[str] = []

    def no_database() -> NoReturn:
        # request_topup swallows errors, so the attempt itself is recorded.
        opened.append("session")
        raise AssertionError("a session was opened")

    monkeypatch.setattr("database.session._get_engine_and_factory_for_current_loop", no_database)

    queued = await topup_hook.request_topup(
        course_id=4, concept_id=1, difficulty="intro", user_id="student"
    )

    assert queued is False
    assert opened == []


@pytest.mark.parametrize("latch", ["", "0", "false"])
def test_worker_with_latch_off_makes_todays_exact_call(
    monkeypatch: pytest.MonkeyPatch, latch: str
) -> None:
    for name, value in (_LISTED | {_TABLES_READY: latch}).items():
        monkeypatch.setenv(name, value)
    calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []

    class Storage:
        def run_upload_worker_loop(self, *args: Any, **kwargs: Any) -> None:
            calls.append((args, kwargs))

    monkeypatch.setattr(teacher_upload_worker, "TeacherWeeklyStorage", Storage)

    teacher_upload_worker.main()

    assert calls == [((), {})]
