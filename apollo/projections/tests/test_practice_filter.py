"""With the stages latch off, the teacher readers must send today's SQL."""

from __future__ import annotations

import pytest

from apollo.projections.practice_filter import (
    practice_attempt_filter,
    practice_message_filter,
)


def test_filters_are_empty_strings_when_latch_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY", raising=False)

    assert (practice_attempt_filter(), practice_message_filter()) == ("", "")
