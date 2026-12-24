"""The worst case the daily cap reserves, and when a deferred job comes back."""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta, timezone
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apollo.stages.authoring import spend
from config import models

_ZONES = st.integers(-14, 14).map(lambda hours: timezone(timedelta(hours=hours)))
_MOMENTS = st.datetimes(
    min_value=datetime(2000, 1, 2), max_value=datetime(2100, 1, 1), timezones=_ZONES
)


def test_worst_case_call_is_the_full_completion_cap_plus_the_input_allowance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No call is allowed to cost more than the cap reserved for it."""
    monkeypatch.setitem(models.STAGE_CALLS, "leak_judge", ("gpt-6.2-sol", "low", 1500, 30.0))

    # 30,000 input tokens at $2 and 1,500 output tokens at $10 per million.
    assert spend.worst_case_call_usd("leak_judge") == Decimal("0.075")


def test_worst_case_job_reads_the_pins_when_called(monkeypatch: pytest.MonkeyPatch) -> None:
    """A moved pin moves the reserve: two writer calls and one of each check."""
    for purpose in ("problem_writer", "cold_solve", "idea_compare", "leak_judge"):
        monkeypatch.setitem(models.STAGE_CALLS, purpose, ("gpt-6.2-sol", "low", 1000, 10.0))
    before = spend.worst_case_job()
    monkeypatch.setitem(
        models.STAGE_CALLS, "problem_writer", ("gpt-6.3-astra", "medium", 1000, 100.0)
    )
    after = spend.worst_case_job()

    assert before == (Decimal("0.35"), 50.0)
    # Each writer call goes from 0.07 to 0.28.
    assert after == (Decimal("0.77"), 230.0)


@given(now=_MOMENTS)
def test_deferred_jobs_come_back_at_the_next_utc_midnight(now: datetime) -> None:
    """The cap and the pause are per UTC day, whatever zone the clock is in."""
    until = spend.next_utc_midnight(now)

    assert until.utcoffset() == timedelta(0)
    assert until.time() == time(0)
    assert now < until <= now + timedelta(days=1)
    assert until.date() == now.astimezone(UTC).date() + timedelta(days=1)
