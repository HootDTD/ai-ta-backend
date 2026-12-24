"""This tree's conftest removes the stage switches a developer's ``.env`` sets."""

from __future__ import annotations

import os
from collections.abc import Iterator

import pytest

from config.settings import APOLLO_STAGES_ENV_NAMES


# Module scope runs before the conftest's function-scoped scrub.
@pytest.fixture(scope="module", autouse=True)
def _ambient_switches() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        for name in APOLLO_STAGES_ENV_NAMES:
            patch.setenv(name, "1")
        yield


def test_ambient_stage_switches_are_scrubbed() -> None:
    assert not set(APOLLO_STAGES_ENV_NAMES) & set(os.environ)
