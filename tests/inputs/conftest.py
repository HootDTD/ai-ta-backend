from __future__ import annotations

from pathlib import Path

import pytest

from tests.inputs import identity as fake_identity
from tests.inputs.pipeline import Pipeline


@pytest.fixture
def identity(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_identity.install(monkeypatch)


@pytest.fixture
def pipeline(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Pipeline:
    return Pipeline(monkeypatch, tmp_path)
