"""Stands in for the owner session that source lookups open, where there is no
Postgres: it takes any statement and returns no rows."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from types import SimpleNamespace


class _LookupSession:
    async def execute(self, statement: object) -> SimpleNamespace:
        return SimpleNamespace(all=list)


@asynccontextmanager
async def open_lookup_session() -> AsyncIterator[_LookupSession]:
    yield _LookupSession()
