"""Section 4's error table: each stage error reaches the student with its code,
status and extra body keys, on the blocking routes and on the stream."""

from __future__ import annotations

import re
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apollo.api import register_exception_handlers, stage_error_handler
from apollo.handlers.chat_stream import _lookup_exception_handler
from apollo.stages import errors

_PRACTICE: dict[str, Any] = {"status": "in_progress"}
_SENT: dict[str, Any] = {"id": 9, "turn_index": 3}

# class, error_code, status, constructor extras (each one is also a body key)
_TABLE: list[tuple[type[errors.StageError], str, int, dict[str, Any]]] = [
    (errors.StagesNotEnabledError, "stages_not_enabled", 409, {}),
    (errors.StageNotAvailableError, "stage_not_available", 409, {}),
    (errors.WrongStageRouteError, "wrong_stage_route", 409, {}),
    (errors.ProblemAlreadyPracticedError, "problem_already_practiced", 409, {}),
    (errors.ProblemRequiredError, "problem_required", 400, {}),
    (errors.StepScriptUnavailableError, "step_script_unavailable", 409, {}),
    (errors.StepScriptChangedError, "step_script_changed", 409, {}),
    (errors.PracticeTurnInProgressError, "practice_turn_in_progress", 409, {}),
    (errors.PracticeTurnConflictError, "practice_turn_conflict", 409, {"practice": _PRACTICE}),
    (
        errors.PracticeFinishedError,
        "practice_finished",
        409,
        {"practice": _PRACTICE, "recap": {"steps": []}},
    ),
    (errors.ActionNotAllowedError, "action_not_allowed", 409, {"practice": _PRACTICE}),
    (errors.TurnLimitReachedError, "turn_limit_reached", 409, {"practice": _PRACTICE}),
    (errors.TutorUnavailableError, "tutor_unavailable", 503, {"student_message": _SENT}),
    (errors.EmptyMessageError, "empty_message", 409, {}),
    (errors.MessageTooLongError, "message_too_long", 409, {}),
    (errors.SessionClosedError, "session_closed", 409, {}),
    (errors.ProblemWithdrawnError, "problem_withdrawn", 409, {}),
]


def _served(exc: errors.StageError) -> tuple[int, Any]:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/raise")
    async def _raise() -> None:
        raise exc

    response = TestClient(app).get("/raise")
    return response.status_code, response.json()


@pytest.mark.parametrize(("cls", "code", "status", "extras"), _TABLE, ids=[r[1] for r in _TABLE])
def test_every_section_4_code_has_its_status_and_extras(
    cls: type[errors.StageError], code: str, status: int, extras: dict[str, Any]
) -> None:
    served_status, body = _served(cls(**extras))
    message = body.pop("message")
    assert (served_status, body) == (status, {"error_code": code, **extras})
    # Student copy: no grading vocabulary, no "level", no em dash, no stage numbers.
    assert message.endswith(".")
    assert not re.search(r"\bband\b|\blevel\b|\u2014|\d", message, re.IGNORECASE)


def test_the_table_lists_every_stage_error() -> None:
    declared = {
        value
        for name, value in vars(errors).items()
        if isinstance(value, type)
        and issubclass(value, errors.StageError)
        and value is not errors.StageError
        and not name.startswith("_")
    }
    assert declared == {row[0] for row in _TABLE}


def test_tutor_unavailable_with_and_without_a_kept_message() -> None:
    assert _served(errors.TutorUnavailableError(student_message=_SENT))[1]["student_message"] == (
        _SENT
    )
    body = _served(errors.TutorUnavailableError(student_message=None))[1]
    assert "student_message" in body and body["student_message"] is None


def test_message_override_replaces_only_the_message() -> None:
    plain = _served(errors.MessageTooLongError())
    custom = _served(errors.MessageTooLongError(message="Your exam answer is too long."))
    assert custom == (plain[0], {**plain[1], "message": "Your exam answer is too long."})
    assert _served(errors.MessageTooLongError()) == plain


def test_stream_error_lookup_finds_the_stage_handler() -> None:
    """chat/stream answers in-band, through the same registered handler."""
    app = FastAPI()
    register_exception_handlers(app)
    assert _lookup_exception_handler(app, errors.ProblemWithdrawnError()) is stage_error_handler
