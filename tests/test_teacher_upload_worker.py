"""The worker process: uploads alone as before, or uploads and authoring in turn."""

from __future__ import annotations

import asyncio
import builtins
from typing import Any

import pytest

import teacher_upload_worker
from apollo.stages.authoring import worker
from config.settings import APOLLO_STAGES_ENV_NAMES

_TABLES_READY, _COURSES, _AUTHORING = APOLLO_STAGES_ENV_NAMES[:3]


class _Stop(BaseException):
    """Ends the endless loop from inside a test."""


class _Storage:
    job_poll_seconds = 2.5

    def __init__(self, *uploads: bool) -> None:
        self.uploads = list(uploads)
        self.loop_calls: list[tuple[tuple[Any, ...], dict[str, Any]]] = []
        self.owners: list[str] = []

    def run_upload_worker_loop(self, *args: Any, **kwargs: Any) -> None:
        self.loop_calls.append((args, kwargs))

    def process_next_upload_job(self, *, lease_owner: str) -> bool:
        if not self.uploads:
            raise _Stop
        self.owners.append(lease_owner)
        return self.uploads.pop(0)


def _storage(monkeypatch: pytest.MonkeyPatch, *uploads: bool) -> _Storage:
    storage = _Storage(*uploads)
    monkeypatch.setattr(teacher_upload_worker, "TeacherWeeklyStorage", lambda: storage)
    return storage


def _authoring_on(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in ((_TABLES_READY, "1"), (_COURSES, "4"), (_AUTHORING, "4")):
        monkeypatch.setenv(name, value)


@pytest.mark.parametrize(
    "env",
    [
        {},
        {_TABLES_READY: "1", _COURSES: "4"},
        {_COURSES: "4", _AUTHORING: "4"},
        {_TABLES_READY: "1", _COURSES: "4", _AUTHORING: "5"},
    ],
    ids=["nothing set", "no authoring list", "latch off", "course not on stages"],
)
def test_worker_off_makes_todays_exact_call(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    storage = _storage(monkeypatch)
    imported: list[str] = []
    real_import = builtins.__import__

    def spy(name: str, *args: Any, **kwargs: Any) -> Any:
        imported.append(name)
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", spy)

    teacher_upload_worker.main()

    assert storage.loop_calls == [((), {})]
    assert [name for name in imported if name.startswith("apollo")] == []


@pytest.mark.parametrize("failure", ["raises", "hangs"])
def test_authoring_failure_or_timeout_never_stops_upload_jobs(
    monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    _authoring_on(monkeypatch)
    storage = _storage(monkeypatch, True, True, True)
    attempts: list[str] = []

    async def broken(*, lease_owner: str) -> bool:
        attempts.append(lease_owner)
        if failure == "hangs":
            await asyncio.sleep(30)
        raise RuntimeError("authoring broke")

    monkeypatch.setattr(worker, "process_next_authoring_job", broken)
    monkeypatch.setattr(worker, "job_time_limit", lambda: 0.01)

    with pytest.raises(_Stop):
        teacher_upload_worker.main()

    assert storage.loop_calls == []
    assert len(attempts) == 3 and set(attempts) == set(storage.owners)


def test_an_upload_failure_does_not_stop_authoring(monkeypatch: pytest.MonkeyPatch) -> None:
    _authoring_on(monkeypatch)
    storage = _storage(monkeypatch)
    outcomes: list[type[BaseException]] = [RuntimeError, _Stop]

    def failing(*, lease_owner: str) -> bool:
        raise outcomes.pop(0)(lease_owner)

    monkeypatch.setattr(storage, "process_next_upload_job", failing)
    authored: list[str] = []

    async def authoring(*, lease_owner: str) -> bool:
        authored.append(lease_owner)
        return True

    monkeypatch.setattr(worker, "process_next_authoring_job", authoring)

    with pytest.raises(_Stop):
        teacher_upload_worker.main()

    assert len(authored) == 1


def test_loop_sleeps_only_when_both_did_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    _authoring_on(monkeypatch)
    _storage(monkeypatch, True, False, False)
    results = [False, True, False]
    slept: list[float] = []

    async def authoring(*, lease_owner: str) -> bool:
        return results.pop(0)

    monkeypatch.setattr(worker, "process_next_authoring_job", authoring)
    monkeypatch.setattr(teacher_upload_worker.time, "sleep", slept.append)

    with pytest.raises(_Stop):
        teacher_upload_worker.main()

    assert slept == [_Storage.job_poll_seconds]
