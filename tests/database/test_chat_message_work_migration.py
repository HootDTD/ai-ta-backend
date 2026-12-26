"""Real-Postgres tests for the chat work migration (20261226120000).

Applies the pinned chain through the stages migration and then this file twice,
then checks columns, CHECKs, RLS as ``app_runtime``, grants and cascades.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy.dialects import postgresql

from database.models import ChatMessageWork
from inputs.work.limits import SKETCH_BYTES
from tests.database import _stages_runtime_db
from tests.database.test_apollo_stages_migration import (
    _CATALOG_SQL,
    _MIGRATIONS,
    _REPO,
    CLASSMATE,
    OUTSIDER,
    OWNER,
    TEACHER,
    _as,
    _insert,
    _rejected,
    _seed,
)

pytestmark = pytest.mark.integration

migrated_stages_db = _stages_runtime_db.migrated_stages_db

_SQL = (_MIGRATIONS / "20261226120000_chat_message_work.sql").read_text(encoding="utf-8")
_TABLE = "app.chat_message_work"
_COUNT = f"SELECT count(*) FROM {_TABLE}"


async def _seed_chats(conn: asyncpg.Connection) -> dict[str, int]:
    """A chat with a user and an assistant message for each of three members."""
    ids = await _seed(conn)
    for name, user in (("owner", OWNER), ("classmate", CLASSMATE), ("teacher", TEACHER)):
        ids[name] = await conn.fetchval(
            "INSERT INTO app.learning_activities (modality, external_id, user_id, course_id) "
            "VALUES ('chat', $1, $2, $3) RETURNING id",
            name,
            user,
            ids["course_a"],
        )
        for index, role in enumerate(("user", "assistant"), start=1):
            ids[f"{name}_{role}"] = await conn.fetchval(
                "INSERT INTO app.chat_messages "
                "(course_id, learning_activity_id, turn_index, external_id, role) "
                "VALUES ($1, $2, $3::integer, $3::integer::text, $4) RETURNING id",
                ids["course_a"],
                ids[name],
                index,
                role,
            )
    return ids


@pytest.fixture(scope="module")
def work_db(migrated_stages_db: str) -> tuple[str, dict[str, int]]:
    dsn = migrated_stages_db.replace("postgresql+asyncpg", "postgresql")

    async def setup() -> dict[str, int]:
        conn = await asyncpg.connect(dsn)
        try:
            for _ in range(2):
                await conn.execute(_SQL)
            return await _seed_chats(conn)
        finally:
            await conn.close()

    return dsn, asyncio.run(setup())


@pytest.fixture
def ids(work_db) -> dict[str, int]:
    return work_db[1]


@pytest_asyncio.fixture
async def conn(work_db):
    connection = await asyncpg.connect(work_db[0])
    transaction = connection.transaction()
    await transaction.start()
    try:
        yield connection
    finally:
        await transaction.rollback()
        await connection.close()


def _row(ids: dict[str, int], **overrides: Any) -> dict[str, Any]:
    return {
        "message_id": ids["owner_user"],
        "course_id": ids["course_a"],
        "learning_activity_id": ids["owner"],
        "speech": '[{"id": "s1"}]',
        "ink": '[{"id": "k1"}]',
        "sketch_png": b"png",
        "sketch_width": 768,
        "sketch_height": 512,
        "reading": '{"summary": "a nozzle"}',
    } | overrides


async def test_orm_maps_exactly_the_migration_columns(conn):
    rows = await conn.fetch(
        "SELECT column_name, is_nullable, upper(data_type) AS sql_type "
        "FROM information_schema.columns "
        "WHERE table_schema = 'app' AND table_name = 'chat_message_work'"
    )
    assert {r["column_name"]: (r["sql_type"], r["is_nullable"] == "YES") for r in rows} == {
        c.name: (c.type.compile(dialect=postgresql.dialect()), bool(c.nullable))
        for c in ChatMessageWork.__table__.columns
    }


async def test_every_foreign_key_cascades_and_leads_an_index(conn):
    keys = await conn.fetch(
        "SELECT a.attname, c.confrelid::regclass::text AS target, c.confdeltype::text AS action, "
        "EXISTS (SELECT 1 FROM pg_index AS i WHERE i.indrelid = c.conrelid "
        "AND i.indkey[0] = c.conkey[1]) AS indexed "
        "FROM pg_constraint AS c JOIN pg_attribute AS a "
        "ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
        f"WHERE c.contype = 'f' AND c.conrelid = '{_TABLE}'::regclass"
    )
    assert {tuple(key) for key in keys} == {
        ("message_id", "app.chat_messages", "c", True),
        ("course_id", "app.courses", "c", True),
        ("learning_activity_id", "app.learning_activities", "c", True),
    }


@pytest.mark.parametrize(
    "overrides",
    [
        {"sketch_png": b"x" * SKETCH_BYTES},
        {"ink": "[]", "sketch_png": None, "sketch_width": None, "sketch_height": None},
    ],
    ids=["largest-sketch", "speech-only"],
)
async def test_legal_rows_are_accepted(conn, ids, overrides):
    assert await _insert(conn, _TABLE, _row(ids, **overrides)) == "INSERT 0 1"


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"speech": "{}"}, "speech__array"),
        ({"ink": "{}"}, "ink__array"),
        ({"reading": "[]"}, "reading__object"),
        ({"sketch_width": None}, "sketch_"),
        ({"sketch_height": None}, "sketch_"),
        ({"ink": "[]", "sketch_png": None}, "sketch_"),
        ({"sketch_png": b"x" * (SKETCH_BYTES + 1)}, "sketch_png__size"),
        (
            {"sketch_png": None, "sketch_width": None, "sketch_height": None},
            "ink_needs_sketch_",
        ),
    ],
)
async def test_checks_reject_bad_rows(conn, ids, overrides, constraint):
    async with _rejected(conn, asyncpg.CheckViolationError) as caught:
        await _insert(conn, _TABLE, _row(ids, **overrides))
    assert caught.value.constraint_name == f"chat_message_work__{constraint}_check"


async def test_reapplying_the_file_changes_nothing(work_db):
    connection = await asyncpg.connect(work_db[0])
    try:
        before = await connection.fetch(_CATALOG_SQL, [_TABLE])
        await connection.execute(_SQL)
        assert await connection.fetch(_CATALOG_SQL, [_TABLE]) == before
    finally:
        await connection.close()


def test_the_whole_file_is_one_transaction():
    head, _, body = _SQL.partition("\nBEGIN;\n")
    assert body.rstrip().endswith("\nCOMMIT;")
    assert not re.search(r"^(CREATE|ALTER|DROP|GRANT|REVOKE|DO)\b", head, re.MULTILINE)


def _do_block(tag: str) -> str:
    match = re.search(rf"DO \${tag}\$.*?\${tag}\$;", _SQL, re.DOTALL)
    assert match
    return match.group(0)


_POLICY_TABLES = ("app.course_memberships", "app.learning_activities", "app.chat_messages")


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ("ALTER ROLE app_runtime RENAME TO gone", "role app_runtime is missing"),
        ("ALTER ROLE authenticated RENAME TO gone", "role authenticated is missing"),
        *[
            (f"ALTER TABLE {table} RENAME TO gone", "app schema v1 is missing")
            for table in ("app.courses", *_POLICY_TABLES)
        ],
        *[
            (
                f"REVOKE SELECT ON {table} FROM PUBLIC, app_runtime, authenticated",
                "lacks SELECT on a policy table",
            )
            for table in _POLICY_TABLES
        ],
    ],
)
async def test_preconditions_name_what_is_missing(conn, tamper, message):
    await conn.execute(tamper)
    async with _rejected(conn, asyncpg.RaiseError) as caught:
        await conn.execute(_do_block("preconditions"))
    assert message in str(caught.value)


_BAD_POLICY = "policy is missing or calls has_course_role"
_HELPER = "internal.has_course_role(course_id, ARRAY['teacher'])"


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        (f"ALTER TABLE {_TABLE} DISABLE ROW LEVEL SECURITY", "lacks forced RLS"),
        (f"ALTER TABLE {_TABLE} NO FORCE ROW LEVEL SECURITY", "lacks forced RLS"),
        (f"DROP POLICY chat_message_work__owner_select ON {_TABLE}", _BAD_POLICY),
        (f"DROP POLICY chat_message_work__owner_insert ON {_TABLE}", _BAD_POLICY),
        (
            f"ALTER POLICY chat_message_work__owner_select ON {_TABLE} USING ({_HELPER})",
            _BAD_POLICY,
        ),
        (f"GRANT SELECT (reading) ON {_TABLE} TO authenticated", "over-granted"),
        (f"GRANT UPDATE (reading) ON {_TABLE} TO app_runtime", "over-granted"),
        (f"GRANT DELETE ON {_TABLE} TO app_runtime", "over-granted"),
    ],
)
async def test_postconditions_reject_a_wrong_catalog(conn, tamper, message):
    await conn.execute(_do_block("postconditions"))
    await conn.execute(tamper)
    async with _rejected(conn, asyncpg.RaiseError) as caught:
        await conn.execute(_do_block("postconditions"))
    assert message in str(caught.value)


async def test_only_app_runtime_may_select_and_insert(conn):
    privileges = ("SELECT", "INSERT", "UPDATE", "DELETE", "TRUNCATE", "REFERENCES", "TRIGGER")
    held = {
        (role, privilege)
        for role in ("anon", "authenticated", "app_runtime")
        for privilege in privileges
        if await conn.fetchval("SELECT has_table_privilege($1, $2, $3)", role, _TABLE, privilege)
    }
    assert held == {("app_runtime", "SELECT"), ("app_runtime", "INSERT")}


async def test_the_owner_stores_and_reads_their_own_work(conn, ids):
    await _as(conn, OWNER)
    assert await _insert(conn, _TABLE, _row(ids)) == "INSERT 0 1"
    assert await conn.fetchval(_COUNT) == 1


# The tables the policies read have RLS of their own, which hides the same rows;
# without it each policy clause has to stand alone.
@pytest.fixture(params=[True, False], ids=["parent-rls", "no-parent-rls"])
async def parent_rls(request, conn):
    if not request.param:
        for table in _POLICY_TABLES:
            await conn.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")


@pytest.mark.usefixtures("parent_rls")
@pytest.mark.parametrize("user", [CLASSMATE, TEACHER, OUTSIDER])
async def test_nobody_else_can_read_it(conn, ids, user):
    await _insert(conn, _TABLE, _row(ids))
    await _as(conn, user)
    assert await conn.fetchval(_COUNT) == 0


@pytest.mark.usefixtures("parent_rls")
@pytest.mark.parametrize(
    ("user", "overrides"),
    [
        (CLASSMATE, {}),
        (CLASSMATE, {"learning_activity_id": "classmate"}),
        (TEACHER, {"learning_activity_id": "teacher"}),
        (OWNER, {"course_id": "course_b"}),
        (OWNER, {"learning_activity_id": "second_chat"}),
        (OWNER, {"message_id": "owner_assistant"}),
    ],
    ids=[
        "a-classmates-message",
        "a-classmates-message-in-ones-own-chat",
        "a-students-message",
        "another-course",
        "another-of-ones-own-chats",
        "an-assistant-message",
    ],
)
async def test_an_insert_is_bound_to_the_callers_own_message(conn, ids, user, overrides):
    second_chat = await conn.fetchval(
        "INSERT INTO app.learning_activities (modality, external_id, user_id, course_id) "
        "VALUES ('chat', 'second', $1, $2) RETURNING id",
        OWNER,
        ids["course_a"],
    )
    await conn.execute(
        "INSERT INTO app.course_memberships (user_id, course_id, role) VALUES ($1, $2, 'student')",
        OWNER,
        ids["course_b"],
    )
    named = ids | {"second_chat": second_chat}
    await _as(conn, user)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, _TABLE, _row(ids, **{k: named[v] for k, v in overrides.items()}))


@pytest.mark.usefixtures("parent_rls")
async def test_a_removed_member_loses_access_to_their_own_work(conn, ids):
    await _insert(conn, _TABLE, _row(ids))
    await conn.execute("DELETE FROM app.course_memberships WHERE user_id = $1", OWNER)
    await _as(conn, OWNER)
    assert await conn.fetchval(_COUNT) == 0
    await conn.execute("RESET ROLE")
    await conn.execute(f"DELETE FROM {_TABLE}")
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, _TABLE, _row(ids))


@pytest.mark.parametrize("statement", [f"UPDATE {_TABLE} SET ink = '[]'", f"DELETE FROM {_TABLE}"])
async def test_stored_work_is_immutable_to_the_owner(conn, ids, statement):
    await _insert(conn, _TABLE, _row(ids))
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute(statement)


@pytest.mark.parametrize(
    ("table", "parent"),
    [
        ("app.chat_messages", "owner_user"),
        ("app.learning_activities", "owner"),
        ("app.courses", "course_a"),
    ],
)
async def test_work_leaves_with_its_parents(conn, ids, table, parent):
    await _insert(conn, _TABLE, _row(ids))
    await conn.execute(f"DELETE FROM {table} WHERE id = $1", ids[parent])
    assert await conn.fetchval(_COUNT) == 0


@pytest.mark.parametrize("script", ["reconcile_copy.sql", "remove_legacy_public_schema.sql"])
async def test_cutover_table_count_ignores_the_table(conn, script):
    sql = (_REPO / "scripts" / "db" / script).read_text(encoding="utf-8")
    match = re.search(r"SELECT count\(\*\) INTO target_count\s+(FROM .*?);", sql, re.DOTALL)
    assert match
    assert await conn.fetchval(f"SELECT count(*) {match.group(1)}") == 28
