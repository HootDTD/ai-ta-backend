"""SQL fragments that keep practice attempts (stages 1 to 3) out of the teacher
readers.

Each is ``""`` while the stages latch is off, so a reader that interpolates one
at the end of a line sends today's statement. The course list is not consulted:
practice rows stay excluded after a course is taken off it.
"""

from __future__ import annotations

from apollo.stages.model import PRACTICE_STAGES
from config.settings import apollo_stages_tables_ready

_PRACTICE_STAGE_LIST = ", ".join(str(stage) for stage in PRACTICE_STAGES)


def _not_practice(attempt_id: str, user_id: str) -> str:
    """The arguments are column names written here, never request values."""
    if not apollo_stages_tables_ready():
        return ""
    return (
        "\n  AND NOT EXISTS (SELECT 1 FROM app.stage_attempts sa"
        f"\n                  WHERE sa.attempt_id = {attempt_id} AND sa.user_id = {user_id}"
        f" AND sa.stage IN ({_PRACTICE_STAGE_LIST}))"
    )


def practice_attempt_filter() -> str:
    """For a query over ``app.problem_attempts pa``."""
    return _not_practice("pa.id", "pa.user_id")


def practice_message_filter() -> str:
    """For ``app.tutoring_messages tm`` joined to ``app.learning_activities la``.
    A message with no attempt is kept."""
    return _not_practice("tm.attempt_id", "la.user_id")
