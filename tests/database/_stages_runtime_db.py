"""A database built from the pinned migration chain, for stage tests that need
its CHECKs, grants and RLS policies (``create_all`` has none of them).

Take the fixture by assignment, never by name import (ruff F401 and F811):
``migrated_stages_db = _stages_runtime_db.migrated_stages_db``. Seed with
``apollo.stages.tests.factories`` as the owner, then ``as_runtime``.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager

import asyncpg
import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from tests.conftest import PGVECTOR_CONNECT_ARGS
from tests.database.test_apollo_stages_migration import (
    _AUTH_BOOTSTRAP,
    _CREATE,
    _DEFAULT_GRANTS,
    _GRANTS,
    _GROUNDING_BUNDLE,
    _INLINE_POLICIES,
    _POLICY_GAPS,
    _PR4,
    _RETRIEVAL,
    _SNAPSHOT,
    _STAGES,
    _dsn,
)

_DB_NAME = "apollo_stages_runtime"


@pytest.fixture(scope="module")
def migrated_stages_db(_pg_url: str) -> Iterator[str]:
    """SQLAlchemy URL of a fresh database, dropped after the module."""
    base_database = make_url(_pg_url).database
    assert base_database

    async def admin_execute(*statements: str) -> None:
        admin = await asyncpg.connect(_dsn(_pg_url, base_database))
        try:
            for statement in statements:
                await admin.execute(statement)
        finally:
            await admin.close()

    async def setup() -> None:
        await admin_execute(
            f'DROP DATABASE IF EXISTS "{_DB_NAME}" WITH (FORCE)', f'CREATE DATABASE "{_DB_NAME}"'
        )
        conn = await asyncpg.connect(_dsn(_pg_url, _DB_NAME))
        try:
            await conn.execute(_AUTH_BOOTSTRAP)
            for migration in (
                _SNAPSHOT,
                _CREATE,
                _RETRIEVAL,
                _GRANTS,
                _POLICY_GAPS,
                _GROUNDING_BUNDLE,
                _INLINE_POLICIES,
                _PR4,
            ):
                await conn.execute(migration.read_text(encoding="utf-8"))
            await conn.execute(_DEFAULT_GRANTS)
            await conn.execute(_STAGES.read_text(encoding="utf-8"))
        finally:
            await conn.close()

    asyncio.run(setup())
    try:
        yield _dsn(_pg_url, _DB_NAME, "postgresql+asyncpg")
    finally:
        asyncio.run(admin_execute(f'DROP DATABASE IF EXISTS "{_DB_NAME}" WITH (FORCE)'))


@asynccontextmanager
async def stages_session(
    url: str, engine: AsyncEngine | None = None
) -> AsyncIterator[AsyncSession]:
    """A session on one connection; everything it commits is rolled back on exit.
    A given ``engine`` is disposed of too."""
    engine = engine or create_async_engine(
        url, poolclass=NullPool, connect_args=PGVECTOR_CONNECT_ARGS
    )
    try:
        async with engine.connect() as conn:
            transaction = await conn.begin()
            session = AsyncSession(
                bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
            )
            try:
                yield session
            finally:
                await session.close()
                await transaction.rollback()
    finally:
        await engine.dispose()


async def _outside_savepoint(session: AsyncSession) -> AsyncConnection:
    """The session's connection with its savepoint released, so that a later
    rollback cannot undo what is set on it."""
    await session.commit()
    conn = session.bind
    assert isinstance(conn, AsyncConnection)
    return conn


async def as_runtime(session: AsyncSession, user_id: str) -> None:
    """database/session.py's enforcement handshake, for the rest of the transaction."""
    conn = await _outside_savepoint(session)
    await conn.execute(text("SET LOCAL ROLE app_runtime"))
    await conn.execute(
        text("SELECT set_config('request.jwt.claims', :claims, true)"),
        {"claims": f'{{"sub":"{user_id}","role":"authenticated"}}'},
    )


async def as_owner(session: AsyncSession) -> None:
    conn = await _outside_savepoint(session)
    await conn.execute(text("RESET ROLE"))


async def add_user(session: AsyncSession, user_id: str, course_id: int, role: str) -> None:
    """An auth user with a membership in the course."""
    await session.execute(
        text("INSERT INTO auth.users (id) VALUES (:user_id) ON CONFLICT DO NOTHING"),
        {"user_id": user_id},
    )
    await session.execute(
        text(
            "INSERT INTO app.course_memberships (user_id, course_id, role) "
            "VALUES (:user_id, :course_id, :role)"
        ),
        {"user_id": user_id, "course_id": course_id, "role": role},
    )
