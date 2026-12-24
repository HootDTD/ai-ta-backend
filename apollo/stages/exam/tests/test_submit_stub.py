"""placeholder: the module that fills this stub deletes this file"""

from __future__ import annotations

from unittest.mock import MagicMock

import pytest

from apollo.stages.errors import StageNotAvailableError
from apollo.stages.exam.submit import handle_exam_done


async def test_exam_submit_stub_raises_stage_not_available() -> None:
    """Until the Exam ships, submitting one is refused and nothing is graded."""
    db = MagicMock()
    with pytest.raises(StageNotAvailableError):
        await handle_exam_done(db, neo=None, session_id=1, user_id="u", ctx=MagicMock())
    assert db.mock_calls == []
