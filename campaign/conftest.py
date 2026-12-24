"""Environment hygiene for the campaign suite."""

from __future__ import annotations

import pytest

from config.settings import APOLLO_STAGES_ENV_NAMES


@pytest.fixture(autouse=True)
def _scrub_apollo_stages_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """A developer's ``.env`` must not switch Apollo stages on inside a test."""
    for name in APOLLO_STAGES_ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
