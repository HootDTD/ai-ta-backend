"""Turns run without a model or course material: a fake for the two calls and no
retrieval, over a database holding what a practice turn reads."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.stages.practice import citations, tutor
from apollo.stages.practice.tests import _env, _lookup
from apollo.stages.practice.tests._model import TurnModel


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> TurnModel:
    fake = TurnModel()
    monkeypatch.setattr(tutor, "call_structured", fake)
    return fake


@pytest.fixture
def no_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(citations, "get_async_session", _lookup.open_lookup_session)
    monkeypatch.setattr(citations, "retrieve_for_question", AsyncMock(return_value=([], {})))
    monkeypatch.setattr(citations, "_excluded_document_ids", AsyncMock(return_value=set()))


@pytest.fixture
async def turn_db(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    engine = await _env.turn_engine()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch, model: TurnModel, no_sources: None) -> Iterator[_env.Env]:
    with _env.open_env(monkeypatch) as opened:
        yield opened
