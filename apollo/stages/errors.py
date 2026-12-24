"""Every refusal the Apollo stages can answer with, one class per wire code.

``apollo.api`` registers a single handler for :class:`StageError`. ``message``
is what the student reads; pass one only where a code covers two situations.
"""

from __future__ import annotations

from typing import Any

from apollo.errors import ApolloError


class StageError(ApolloError):
    error_code: str
    message: str
    status_code: int = 409

    def __init__(self, *, message: str | None = None) -> None:
        if message is not None:
            self.message = message
        super().__init__(self.message)

    @property
    def extras(self) -> dict[str, Any]:
        """Body keys beside ``error_code`` and ``message``."""
        return {}


class _PracticeViewError(StageError):
    """Carries the practice view, so the client can redraw without a re-read."""

    def __init__(self, *, practice: dict[str, Any], message: str | None = None) -> None:
        self.practice = practice
        super().__init__(message=message)

    @property
    def extras(self) -> dict[str, Any]:
        return {"practice": self.practice}


class StagesNotEnabledError(StageError):
    error_code = "stages_not_enabled"
    message = "Practice stages aren't turned on for this course."


class StageNotAvailableError(StageError):
    error_code = "stage_not_available"
    message = "That way of working isn't available yet."


class WrongStageRouteError(StageError):
    error_code = "wrong_stage_route"
    message = "That action doesn't belong to this session."


class ProblemAlreadyPracticedError(StageError):
    error_code = "problem_already_practiced"
    message = "Hoot already walked you through this problem, so it can't be graded."


class ProblemRequiredError(StageError):
    error_code = "problem_required"
    status_code = 400
    message = "Pick a problem to start."


class StepScriptUnavailableError(StageError):
    error_code = "step_script_unavailable"
    message = "Step-by-step help isn't ready for this problem yet."


class StepScriptChangedError(StageError):
    error_code = "step_script_changed"
    message = "This problem's steps changed. Start the problem again."


class PracticeTurnInProgressError(StageError):
    error_code = "practice_turn_in_progress"
    message = "Hoot is still replying. Give it a moment."


class PracticeTurnConflictError(_PracticeViewError):
    error_code = "practice_turn_conflict"
    message = "This page is out of date. Refresh to continue."


class PracticeFinishedError(_PracticeViewError):
    error_code = "practice_finished"
    message = "You've already finished this problem."

    def __init__(
        self, *, practice: dict[str, Any], recap: dict[str, Any], message: str | None = None
    ) -> None:
        self.recap = recap
        super().__init__(practice=practice, message=message)

    @property
    def extras(self) -> dict[str, Any]:
        return {**super().extras, "recap": self.recap}


class ActionNotAllowedError(_PracticeViewError):
    error_code = "action_not_allowed"
    message = "You can't do that at this point."


class TurnLimitReachedError(_PracticeViewError):
    error_code = "turn_limit_reached"
    message = "This problem has reached its message limit. Start it again to keep going."


class TutorUnavailableError(StageError):
    error_code = "tutor_unavailable"
    status_code = 503
    message = "Hoot couldn't reply just now. Please try again."

    def __init__(
        self, *, student_message: dict[str, Any] | None, message: str | None = None
    ) -> None:
        self.student_message = student_message
        super().__init__(message=message)

    @property
    def extras(self) -> dict[str, Any]:
        return {"student_message": self.student_message}


class EmptyMessageError(StageError):
    error_code = "empty_message"
    message = "Type a message first."


class MessageTooLongError(StageError):
    error_code = "message_too_long"
    message = "That message is too long. Shorten it and try again."


class SessionClosedError(StageError):
    error_code = "session_closed"
    message = "This session has ended. Start the problem again."


class ProblemWithdrawnError(StageError):
    error_code = "problem_withdrawn"
    message = "This problem was removed. Pick another one."
