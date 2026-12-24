"""Apollo stage switches in ``config/settings.py`` (contracts 2.1).

Every switch is off when blank, is read per call, and is scrubbed from the
ambient environment so a developer's ``.env`` cannot change a test.
"""

from __future__ import annotations

from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

# The scrub check, run again under ``tests/conftest.py``.
from apollo.stages.tests.test_env_scrub import (  # noqa: F401
    _ambient_switches,
    test_ambient_stage_switches_are_scrubbed,
)
from config import settings
from tests.gates_p32.conftest import _LADDER_ENV

pytestmark = pytest.mark.unit

_LATCH = "APOLLO_STAGES_TABLES_READY"
_COURSES = "APOLLO_STAGES_COURSE_IDS"
_AUTHORING = "APOLLO_STAGES_AUTHORING_COURSE_IDS"
_GENERATED_ONLY = "APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS"
_CAP = "APOLLO_STAGES_AUTHORING_DAILY_USD_CAP"
_REASONING = "APOLLO_REASONING_GRADING_COURSE_IDS"

# Any value os.environ accepts.
_ENV_TEXT = st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\x00"))


def test_every_switch_is_in_the_scrub_list():
    """A name missing from the list would leak from a developer's ``.env``."""
    assert set(settings.APOLLO_STAGES_ENV_NAMES) == {
        _LATCH,
        _COURSES,
        _AUTHORING,
        _GENERATED_ONLY,
        _CAP,
        _REASONING,
    }


def test_the_gate_suites_own_scrub_list_has_every_switch():
    """``tests/gates_p32`` and ``tests/gates_bands`` promise to clear what a gate could read."""
    assert set(settings.APOLLO_STAGES_ENV_NAMES) <= set(_LADDER_ENV)


def test_every_switch_is_off_when_unset():
    assert settings.apollo_stages_tables_ready() is False
    assert settings.apollo_stages_course_ids() == frozenset()
    assert settings.apollo_stages_enabled_for_course(1) is False
    assert settings.apollo_stages_authoring_course_ids() == frozenset()
    assert settings.apollo_stages_authoring_enabled_for_course(1) is False
    assert settings.apollo_stages_generated_practice_only(1) is False
    assert settings.apollo_reasoning_grading_for_course(1) is False
    assert settings.apollo_stages_authoring_daily_usd_cap() == Decimal("5.00")


@pytest.mark.parametrize("raw", ["", "   ", "0", "false", "OFF", "No", " off "])
def test_latch_stays_off_for_blank_and_falsy_values(monkeypatch, raw):
    monkeypatch.setenv(_LATCH, raw)
    assert settings.apollo_stages_tables_ready() is False


@pytest.mark.parametrize("raw", ["1", "true", "ON", "yes"])
def test_latch_on_for_truthy_values(monkeypatch, raw):
    monkeypatch.setenv(_LATCH, raw)
    assert settings.apollo_stages_tables_ready() is True


def test_listed_course_is_off_until_the_latch_is_set(monkeypatch):
    monkeypatch.setenv(_COURSES, "7")
    assert settings.apollo_stages_enabled_for_course(7) is False
    monkeypatch.setenv(_LATCH, "1")
    assert settings.apollo_stages_enabled_for_course(7) is True
    assert settings.apollo_stages_enabled_for_course(8) is False
    assert settings.apollo_stages_enabled_for_course(None) is False


def test_authoring_needs_the_latch_the_course_list_and_its_own_list(monkeypatch):
    monkeypatch.setenv(_AUTHORING, "7,8")
    monkeypatch.setenv(_COURSES, "7")
    assert settings.apollo_stages_authoring_enabled_for_course(7) is False
    monkeypatch.setenv(_LATCH, "1")
    assert settings.apollo_stages_authoring_enabled_for_course(7) is True
    assert settings.apollo_stages_authoring_enabled_for_course(8) is False
    monkeypatch.setenv(_AUTHORING, "")
    assert settings.apollo_stages_authoring_enabled_for_course(7) is False


@pytest.mark.parametrize(
    ("env_name", "helper"),
    [
        (_GENERATED_ONLY, settings.apollo_stages_generated_practice_only),
        (_REASONING, settings.apollo_reasoning_grading_for_course),
    ],
)
def test_independent_course_switches_do_not_wait_for_the_latch(monkeypatch, env_name, helper):
    monkeypatch.setenv(env_name, "7")
    assert helper(7) is True
    assert helper(8) is False
    assert helper(None) is False
    monkeypatch.setenv(env_name, "8")
    assert helper(7) is False


@pytest.mark.parametrize(
    ("env_name", "helper"),
    [
        (_COURSES, settings.apollo_stages_course_ids),
        (_AUTHORING, settings.apollo_stages_authoring_course_ids),
    ],
)
def test_course_lists_drop_junk_and_are_read_on_every_call(monkeypatch, env_name, helper):
    monkeypatch.setenv(env_name, " 7, ,x,-2,0,3.5,9 ")
    assert helper() == frozenset({7, 9})
    assert isinstance(helper(), frozenset)
    monkeypatch.setenv(env_name, "11")
    assert helper() == frozenset({11})


@given(raw=_ENV_TEXT)
def test_course_list_never_yields_a_non_positive_id(raw):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(_COURSES, raw)
        assert all(course_id > 0 for course_id in settings.apollo_stages_course_ids())


def test_daily_cap_is_read_on_every_call(monkeypatch):
    for raw, expected in [("12.50", "12.50"), (" 0 ", "0"), ("7", "7")]:
        monkeypatch.setenv(_CAP, raw)
        assert settings.apollo_stages_authoring_daily_usd_cap() == Decimal(expected)


@pytest.mark.parametrize("raw", ["", "   "])
def test_blank_daily_cap_is_the_default_and_is_not_reported(monkeypatch, caplog, raw):
    settings._warn_bad_daily_cap.cache_clear()
    monkeypatch.setenv(_CAP, raw)
    assert settings.apollo_stages_authoring_daily_usd_cap() == Decimal("5.00")
    assert caplog.records == []


@pytest.mark.parametrize("raw", ["-1", "free", "NaN", "sNaN", "Infinity"])
def test_bad_daily_cap_falls_back_to_the_default_and_logs_once(monkeypatch, caplog, raw):
    settings._warn_bad_daily_cap.cache_clear()
    monkeypatch.setenv(_CAP, raw)
    for _ in range(3):
        assert settings.apollo_stages_authoring_daily_usd_cap() == Decimal("5.00")
    assert [record.levelname for record in caplog.records] == ["WARNING"]
    assert f"{_CAP}={raw!r}" in caplog.text


def test_each_new_bad_daily_cap_is_reported(monkeypatch, caplog):
    """Logging once is per value: a second mistake must not be silent."""
    settings._warn_bad_daily_cap.cache_clear()
    for raw in ("free", "-1"):
        monkeypatch.setenv(_CAP, raw)
        settings.apollo_stages_authoring_daily_usd_cap()
    assert len(caplog.records) == 2


@given(raw=_ENV_TEXT)
def test_daily_cap_is_always_a_finite_non_negative_amount(raw):
    with pytest.MonkeyPatch.context() as patch:
        patch.setenv(_CAP, raw)
        cap = settings.apollo_stages_authoring_daily_usd_cap()
    assert cap.is_finite() and cap >= 0
