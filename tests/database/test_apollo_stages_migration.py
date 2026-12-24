"""Real-Postgres tests for the Apollo stages migration (20261223120000).

Applies the pinned chain through the stages migration (twice) on a fresh
database, then checks columns, named CHECKs, RLS behaviour as ``app_runtime``,
grants, cascades, job deduplication, and that the ORM writes what the DDL
accepts. The whole active chain cannot run on the auth shim
(``20260730120000`` needs ``auth.users.email``), hence the pinned list.
"""

from __future__ import annotations

import asyncio
import re
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import asyncpg
import pytest
import pytest_asyncio
from sqlalchemy import select, text, update
from sqlalchemy.dialects import postgresql
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from apollo.persistence.stage_models import (
    ProblemAuthoringJob,
    ProblemStepScript,
    StageAttempt,
)
from tests.database.test_db17_index_allowlist import _FK_QUERY, _INDEX_QUERY

pytestmark = pytest.mark.integration

_REPO = Path(__file__).resolve().parents[2]
_MIGRATIONS = _REPO / "supabase" / "migrations"
_SNAPSHOT = _MIGRATIONS / "20260717032246_legacy_public_snapshot.sql"
_CREATE = _MIGRATIONS / "20260717035041_create_app_schema_v1.sql"
_RETRIEVAL = _MIGRATIONS / "20260717050000_retrieval_functions_v1.sql"
_GRANTS = _MIGRATIONS / "20260722120000_db08b_rls_enforcement_grants.sql"
_POLICY_GAPS = _MIGRATIONS / "20260723060000_db08c_rls_write_policy_gaps.sql"
_GROUNDING_BUNDLE = _MIGRATIONS / "20260728120000_apollo_grounding_bundle.sql"
_INLINE_POLICIES = _MIGRATIONS / "20260731120000_db08d_rls_inline_membership_policies.sql"
_PR4 = _MIGRATIONS / "20260731130000_pr4_hybrid_search_stored_halfvec.sql"
_STAGES = _MIGRATIONS / "20261223120000_apollo_stages.sql"
_DB_NAME = "apollo_stages_migration"

OWNER = "a1000000-0000-4000-8000-000000000001"
CLASSMATE = "a2000000-0000-4000-8000-000000000002"
TEACHER = "a3000000-0000-4000-8000-000000000003"
OTHER_TEACHER = "b2000000-0000-4000-8000-000000000005"
OUTSIDER = "c0000000-0000-4000-8000-000000000006"

_TABLES = (
    ("app", "stage_attempts"),
    ("internal", "problem_step_scripts"),
    ("internal", "problem_authoring_jobs"),
)

# Same Supabase Auth role/function shim as the other real-Postgres migration tests.
_AUTH_BOOTSTRAP = """
DO $roles$
BEGIN
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    CREATE ROLE anon NOLOGIN;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    CREATE ROLE authenticated NOLOGIN NOBYPASSRLS;
  END IF;
  IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'service_role') THEN
    CREATE ROLE service_role NOLOGIN BYPASSRLS;
  END IF;
END
$roles$;
CREATE SCHEMA auth;
CREATE TABLE auth.users (id uuid PRIMARY KEY);
CREATE FUNCTION auth.uid() RETURNS uuid
LANGUAGE sql STABLE SET search_path = '' AS $$
  SELECT (nullif(current_setting('request.jwt.claims', true), '')::json->>'sub')::uuid
$$;
GRANT USAGE ON SCHEMA auth TO anon, authenticated;
GRANT EXECUTE ON FUNCTION auth.uid() TO anon, authenticated;
"""

# Supabase projects can grant new tables to these roles by default; without this
# the stages file's REVOKE lines would have nothing to remove here.
_DEFAULT_GRANTS = """
ALTER DEFAULT PRIVILEGES IN SCHEMA app, internal
    GRANT ALL ON TABLES TO PUBLIC, anon, authenticated;
"""


def _dsn(url: str, database: str, driver: str = "postgresql") -> str:
    return (
        make_url(url)
        .set(drivername=driver, database=database)
        .render_as_string(hide_password=False)
    )


async def _seed(conn: asyncpg.Connection) -> dict[str, int]:
    """Two courses. Course A: a teacher and two students with attempts."""
    await conn.executemany(
        "INSERT INTO auth.users (id) VALUES ($1)",
        [(u,) for u in (OWNER, CLASSMATE, TEACHER, OTHER_TEACHER, OUTSIDER)],
    )
    ids: dict[str, int] = {}
    for tag in ("a", "b"):
        ids[f"course_{tag}"] = await conn.fetchval(
            "INSERT INTO app.courses (name, slug, subject_name) "
            "VALUES ($1, $1, 'Physics') RETURNING id",
            f"course-{tag}",
        )
    await conn.executemany(
        "INSERT INTO app.course_memberships (user_id, course_id, role) VALUES ($1, $2, $3)",
        [
            (OWNER, ids["course_a"], "student"),
            (CLASSMATE, ids["course_a"], "student"),
            (TEACHER, ids["course_a"], "teacher"),
            (OTHER_TEACHER, ids["course_b"], "teacher"),
        ],
    )
    for key in ("concept", "empty_concept"):
        ids[key] = await conn.fetchval(
            "INSERT INTO app.concepts "
            "(course_id, subject_slug, subject_display_name, slug, display_name) "
            "VALUES ($1, 'physics', 'Physics', $2, $2) RETURNING id",
            ids["course_a"],
            key,
        )
    for key in ("p1", "p2", "p3", "unused_problem"):
        ids[key] = await conn.fetchval(
            "INSERT INTO app.problems "
            "(course_id, concept_id, problem_code, difficulty, problem_text, reference_solution) "
            "VALUES ($1, $2, $3, 'standard', 'solve for x', '{}'::jsonb) RETURNING id",
            ids["course_a"],
            ids["concept"],
            key,
        )
    for tag, user in (("owner", OWNER), ("classmate", CLASSMATE)):
        activity = await conn.fetchval(
            "INSERT INTO app.learning_activities (modality, user_id, course_id, status, phase) "
            "VALUES ('tutoring', $1, $2, 'active', 'TEACHING') RETURNING id",
            user,
            ids["course_a"],
        )
        for problem in ("p1", "p2", "p3"):
            ids[f"{tag}_{problem}"] = await conn.fetchval(
                "INSERT INTO app.problem_attempts "
                "(course_id, user_id, learning_activity_id, problem_id, difficulty) "
                "VALUES ($1, $2, $3, $4, 'standard') RETURNING id",
                ids["course_a"],
                user,
                activity,
                ids[problem],
            )
    return ids


@pytest.fixture(scope="module")
def stages_db(request: pytest.FixtureRequest):
    """Fresh database: pinned chain, the stages file twice, then seed rows."""
    pg_url = request.getfixturevalue("_pg_url")
    base_database = make_url(pg_url).database
    assert base_database
    admin_dsn = _dsn(pg_url, base_database)
    test_dsn = _dsn(pg_url, _DB_NAME)

    async def admin_execute(*statements: str) -> None:
        admin = await asyncpg.connect(admin_dsn)
        try:
            for statement in statements:
                await admin.execute(statement)
        finally:
            await admin.close()

    async def setup() -> dict[str, int]:
        await admin_execute(
            f'DROP DATABASE IF EXISTS "{_DB_NAME}" WITH (FORCE)',
            f'CREATE DATABASE "{_DB_NAME}"',
        )
        conn = await asyncpg.connect(test_dsn)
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
            for _ in range(2):
                await conn.execute(_STAGES.read_text(encoding="utf-8"))
            return await _seed(conn)
        finally:
            await conn.close()

    ids = asyncio.run(setup())
    try:
        yield {
            "dsn": test_dsn,
            "url": _dsn(pg_url, _DB_NAME, "postgresql+asyncpg"),
            "ids": ids,
        }
    finally:
        asyncio.run(admin_execute(f'DROP DATABASE IF EXISTS "{_DB_NAME}" WITH (FORCE)'))


@pytest.fixture
def ids(stages_db) -> dict[str, int]:
    return stages_db["ids"]


@pytest_asyncio.fixture
async def conn(stages_db):
    """Owner connection inside a transaction that is rolled back."""
    connection = await asyncpg.connect(stages_db["dsn"])
    tx = connection.transaction()
    await tx.start()
    try:
        yield connection
    finally:
        await tx.rollback()
        await connection.close()


async def _as(conn: asyncpg.Connection, user_id: str, role: str = "app_runtime") -> None:
    """database/session.py's enforcement handshake."""
    await conn.execute(f"SET LOCAL ROLE {role}")
    await conn.execute(
        "SELECT set_config('request.jwt.claims', $1, true)",
        f'{{"sub":"{user_id}","role":"authenticated"}}',
    )


async def _owner(conn: asyncpg.Connection) -> None:
    await conn.execute("RESET ROLE")


@asynccontextmanager
async def _rejected(conn: asyncpg.Connection, error: type[Exception]):
    """Expect ``error`` without losing the surrounding transaction."""
    with pytest.raises(error) as caught:
        async with conn.transaction():
            yield caught


async def _insert(conn: asyncpg.Connection, table: str, values: dict[str, Any]) -> str:
    columns = ", ".join(values)
    params = ", ".join(f"${i}" for i in range(1, len(values) + 1))
    return await conn.execute(
        f"INSERT INTO {table} ({columns}) VALUES ({params})", *values.values()
    )


def _stage_row(ids, attempt: str = "owner_p1", **overrides: Any) -> dict[str, Any]:
    user = OWNER if attempt.startswith("owner") else CLASSMATE
    return {
        "attempt_id": ids[attempt],
        "course_id": ids["course_a"],
        "user_id": user,
        "problem_id": ids[attempt.split("_", 1)[1]],
        "stage": 1,
        "started_stage": 1,
    } | overrides


def _script_row(ids, **overrides: Any) -> dict[str, Any]:
    return {
        "problem_id": ids["p1"],
        "course_id": ids["course_a"],
        "status": "usable",
        "script_sha": "sha",
        "solution_fingerprint": "fp",
    } | overrides


def _job_row(ids, **overrides: Any) -> dict[str, Any]:
    return {
        "course_id": ids["course_a"],
        "concept_id": ids["concept"],
        "difficulty": "intro",
        "kind": "problem",
    } | overrides


# ===========================================================================
# 1. Columns.
# ===========================================================================

_NOW = "now()"
_EMPTY = "'{}'::jsonb"
_EXPECTED_COLUMNS: dict[str, dict[str, tuple[str, str, str | None]]] = {
    "stage_attempts": {
        "attempt_id": ("bigint", "NO", None),
        "course_id": ("bigint", "NO", None),
        "user_id": ("uuid", "NO", None),
        "problem_id": ("bigint", "NO", None),
        "stage": ("smallint", "NO", None),
        "started_stage": ("smallint", "NO", None),
        "opened_at": ("timestamp with time zone", "YES", None),
        "practice_state": ("jsonb", "NO", _EMPTY),
        "practice_rev": ("integer", "NO", "0"),
        "turn_claimed_at": ("timestamp with time zone", "YES", None),
        "practice_completed_at": ("timestamp with time zone", "YES", None),
        "xp_awarded": ("integer", "YES", None),
        "report": ("jsonb", "YES", None),
        "created_at": ("timestamp with time zone", "NO", _NOW),
        "updated_at": ("timestamp with time zone", "NO", _NOW),
    },
    "problem_step_scripts": {
        "problem_id": ("bigint", "NO", None),
        "course_id": ("bigint", "NO", None),
        "status": ("text", "NO", None),
        "unusable_reason": ("text", "YES", None),
        "script": ("jsonb", "NO", _EMPTY),
        "script_sha": ("text", "NO", None),
        "solution_fingerprint": ("text", "NO", None),
        "model": ("text", "YES", None),
        "reasoning_effort": ("text", "YES", None),
        "created_at": ("timestamp with time zone", "NO", _NOW),
        "updated_at": ("timestamp with time zone", "NO", _NOW),
    },
    "problem_authoring_jobs": {
        "id": ("bigint", "NO", None),
        "course_id": ("bigint", "NO", None),
        "concept_id": ("bigint", "NO", None),
        "difficulty": ("text", "NO", None),
        "kind": ("text", "NO", None),
        "problem_id": ("bigint", "YES", None),
        "slot": ("smallint", "NO", "0"),
        "state": ("text", "NO", "'queued'::text"),
        "lease_owner": ("text", "YES", None),
        "lease_expires_at": ("timestamp with time zone", "YES", None),
        "attempt_count": ("integer", "NO", "0"),
        "next_attempt_at": ("timestamp with time zone", "YES", None),
        "last_error": ("text", "YES", None),
        "discard_check": ("text", "YES", None),
        "discard_reason": ("text", "YES", None),
        "result_problem_id": ("bigint", "YES", None),
        "model": ("text", "YES", None),
        "llm_calls": ("integer", "NO", "0"),
        "llm_tokens_in": ("bigint", "NO", "0"),
        "llm_tokens_out": ("bigint", "NO", "0"),
        "llm_cost_usd": ("numeric", "NO", "0"),
        "created_at": ("timestamp with time zone", "NO", _NOW),
        "updated_at": ("timestamp with time zone", "NO", _NOW),
        "finished_at": ("timestamp with time zone", "YES", None),
    },
}


@pytest.mark.parametrize(("schema", "table"), _TABLES)
async def test_columns_types_nullability_and_defaults(conn, schema, table):
    rows = await conn.fetch(
        "SELECT column_name, data_type, is_nullable, column_default "
        "FROM information_schema.columns WHERE table_schema = $1 AND table_name = $2",
        schema,
        table,
    )
    actual = {
        r["column_name"]: (r["data_type"], r["is_nullable"], r["column_default"]) for r in rows
    }
    assert actual == _EXPECTED_COLUMNS[table]


@pytest.mark.parametrize("model", [StageAttempt, ProblemStepScript, ProblemAuthoringJob])
async def test_orm_maps_exactly_the_migration_columns(conn, model):
    """A column on one side only breaks every ORM select, or is never written."""
    rows = await conn.fetch(
        "SELECT column_name, is_nullable, upper(data_type) || CASE data_type "
        "WHEN 'numeric' THEN format('(%s, %s)', numeric_precision, numeric_scale) "
        "ELSE '' END AS sql_type FROM information_schema.columns "
        "WHERE table_schema = $1 AND table_name = $2",
        model.__table__.schema,
        model.__table__.name,
    )
    assert {r["column_name"]: (r["sql_type"], r["is_nullable"] == "YES") for r in rows} == {
        c.name: (c.type.compile(dialect=postgresql.dialect()), bool(c.nullable))
        for c in model.__table__.columns
    }


async def test_job_id_is_identity_by_default_and_cost_keeps_six_decimals(conn):
    assert (
        await conn.fetchval(
            "SELECT identity_generation FROM information_schema.columns "
            "WHERE table_schema = 'internal' AND table_name = 'problem_authoring_jobs' "
            "AND column_name = 'id'"
        )
        == "BY DEFAULT"
    )
    row = await conn.fetchrow(
        "SELECT numeric_precision, numeric_scale FROM information_schema.columns "
        "WHERE table_name = 'problem_authoring_jobs' AND column_name = 'llm_cost_usd'"
    )
    assert tuple(row) == (12, 6)


_OPEN_STATES = "(state = ANY (ARRAY['queued'::text, 'processing'::text]))"
# name: (unique, key columns or expressions, partial predicate)
_EXPECTED_INDEXES: dict[str, tuple[bool, tuple[str, ...], str | None]] = {
    "stage_attempts_pkey": (True, ("attempt_id",), None),
    "stage_attempts__user_course__idx": (False, ("user_id", "course_id"), None),
    "stage_attempts__problem_user_stage__idx": (False, ("problem_id", "user_id", "stage"), None),
    "stage_attempts__course_id__idx": (False, ("course_id",), None),
    "problem_step_scripts_pkey": (True, ("problem_id",), None),
    "problem_step_scripts__course_status__idx": (False, ("course_id", "status"), None),
    "problem_authoring_jobs_pkey": (True, ("id",), None),
    "problem_authoring_jobs__open_slot__uidx": (
        True,
        (
            "course_id",
            "concept_id",
            "difficulty",
            "kind",
            "COALESCE(problem_id, 0::bigint)",
            "slot",
        ),
        _OPEN_STATES,
    ),
    "problem_authoring_jobs__dequeue__idx": (
        False,
        ("state", "next_attempt_at", "created_at"),
        None,
    ),
    "problem_authoring_jobs__concept_finished__idx": (False, ("concept_id", "finished_at"), None),
    "problem_authoring_jobs__course_created__idx": (False, ("course_id", "created_at"), None),
    "problem_authoring_jobs__problem_id__idx": (False, ("problem_id",), "(problem_id IS NOT NULL)"),
    "problem_authoring_jobs__result_problem_id__idx": (
        False,
        ("result_problem_id",),
        "(result_problem_id IS NOT NULL)",
    ),
}


async def _stage_catalog(conn: asyncpg.Connection, query: str) -> list[asyncpg.Record]:
    return [
        row for row in await conn.fetch(query) if (row["schema_name"], row["table_name"]) in _TABLES
    ]


async def test_indexes_keep_their_columns_and_predicates(conn):
    assert {
        r["index_name"]: (r["is_unique"], tuple(r["key_defs"]), r["predicate"])
        for r in await _stage_catalog(conn, _INDEX_QUERY)
    } == _EXPECTED_INDEXES


async def test_every_foreign_key_column_leads_an_index(conn):
    """The DB-17 house rule; a partial index counts, as it does there."""
    indexes = await _stage_catalog(conn, _INDEX_QUERY)
    uncovered = [
        fk["constraint_name"]
        for fk in await _stage_catalog(conn, _FK_QUERY)
        if not any(
            index["table_name"] == fk["table_name"]
            and index["key_defs"][: len(fk["fk_columns"])] == fk["fk_columns"]
            for index in indexes
        )
    ]
    assert uncovered == []


# ===========================================================================
# 2. Named CHECKs.
# ===========================================================================

_AT = datetime(2026, 12, 23, tzinfo=UTC)


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        # Stage 4 is never given a row.
        ({"stage": 4, "started_stage": 4}, {"stage", "started_stage"}),
        ({"stage": 1, "started_stage": 4}, {"started_stage"}),
        ({"stage": 0, "started_stage": 2}, {"stage"}),
        # A session only ever drops to more help.
        ({"stage": 3, "started_stage": 2}, {"stage_order"}),
        # Exam and practice never turn into each other.
        ({"stage": 3, "started_stage": 5}, {"stage_order"}),
        ({"practice_rev": -1}, {"practice_rev"}),
        ({"practice_completed_at": _AT, "xp_awarded": -1}, {"xp_awarded"}),
        ({"practice_completed_at": _AT}, {"completion"}),
        ({"xp_awarded": 5}, {"completion"}),
        (
            {"stage": 5, "started_stage": 5, "practice_completed_at": _AT, "xp_awarded": 5},
            {"completion"},
        ),
        ({"stage": 5, "started_stage": 5, "opened_at": _AT}, {"opened_at"}),
        ({"stage": 5, "started_stage": 5, "turn_claimed_at": _AT}, {"turn_claimed_at"}),
        ({"report": "{}"}, {"report"}),
        ({"stage": 5, "started_stage": 5, "report": "[]"}, {"report"}),
        ({"stage": 5, "started_stage": 5, "report": "null"}, {"report"}),
        ({"practice_state": "[]"}, {"practice_state__object"}),
    ],
)
async def test_stage_attempt_checks_reject_bad_rows(conn, ids, overrides, constraint):
    async with _rejected(conn, asyncpg.CheckViolationError) as caught:
        await _insert(conn, "app.stage_attempts", _stage_row(ids, **overrides))
    allowed = {
        f"stage_attempts__{name}{'_check' if name.endswith('__object') else '__check'}"
        for name in constraint
    }
    assert caught.value.constraint_name in allowed


@pytest.mark.parametrize(
    "overrides",
    [
        {"stage": 1, "started_stage": 3},
        {"practice_completed_at": _AT, "xp_awarded": 0, "opened_at": _AT},
        {"stage": 5, "started_stage": 5, "report": '{"score": 1}'},
    ],
)
async def test_stage_attempt_checks_accept_legal_rows(conn, ids, overrides):
    status = await _insert(conn, "app.stage_attempts", _stage_row(ids, **overrides))
    assert status == "INSERT 0 1"


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"status": "draft"}, "problem_step_scripts__status__check"),
        ({"script": "[]"}, "problem_step_scripts__script__object_check"),
    ],
)
async def test_step_script_checks_reject_bad_rows(conn, ids, overrides, constraint):
    async with _rejected(conn, asyncpg.CheckViolationError) as caught:
        await _insert(conn, "internal.problem_step_scripts", _script_row(ids, **overrides))
    assert caught.value.constraint_name == constraint


@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"difficulty": "easy"}, "difficulty"),
        ({"kind": "rubric"}, "kind"),
        ({"state": "done"}, "state"),
        ({"kind": "step_script"}, "step_script_problem"),
        ({"slot": -1}, "counts"),
        ({"attempt_count": -1}, "counts"),
        ({"llm_calls": -1}, "counts"),
        ({"llm_tokens_in": -1}, "counts"),
        ({"llm_tokens_out": -1}, "counts"),
        ({"llm_cost_usd": Decimal("-1")}, "counts"),
    ],
)
async def test_job_checks_reject_bad_rows(conn, ids, overrides, constraint):
    async with _rejected(conn, asyncpg.CheckViolationError) as caught:
        await _insert(conn, "internal.problem_authoring_jobs", _job_row(ids, **overrides))
    assert caught.value.constraint_name == f"problem_authoring_jobs__{constraint}__check"


# ===========================================================================
# 3. Re-apply.
# ===========================================================================

_CATALOG_SQL = """
SELECT 'constraint' AS kind, conrelid::regclass::text || ' ' || conname || ' '
       || pg_get_constraintdef(oid) AS item
  FROM pg_constraint WHERE conrelid = ANY ($1::regclass[])
UNION ALL
SELECT 'index', indexdef FROM pg_indexes WHERE schemaname || '.' || tablename = ANY ($1::text[])
UNION ALL
SELECT 'policy', polname || ' ' || coalesce(pg_get_expr(polqual, polrelid), '')
       || ' ' || coalesce(pg_get_expr(polwithcheck, polrelid), '')
  FROM pg_policy WHERE polrelid = ANY ($1::regclass[])
UNION ALL
SELECT 'grant', oid::regclass::text || ' ' || coalesce(relacl::text, '')
  FROM pg_class WHERE oid = ANY ($1::regclass[])
UNION ALL
SELECT 'column grant', attrelid::regclass::text || ' ' || attname || ' ' || attacl::text
  FROM pg_attribute WHERE attrelid = ANY ($1::regclass[]) AND attacl IS NOT NULL
ORDER BY 1, 2
"""


async def test_reapplying_the_file_changes_nothing(stages_db):
    connection = await asyncpg.connect(stages_db["dsn"])
    try:
        names = [f"{schema}.{table}" for schema, table in _TABLES]
        before = await connection.fetch(_CATALOG_SQL, names)
        await connection.execute(_STAGES.read_text(encoding="utf-8"))
        assert await connection.fetch(_CATALOG_SQL, names) == before
    finally:
        await connection.close()


def test_the_whole_file_is_one_transaction():
    """psql runs a file statement by statement: a failed check must undo all of it."""
    head, _, body = _STAGES.read_text(encoding="utf-8").partition("\nBEGIN;\n")
    assert body.rstrip().endswith("\nCOMMIT;")
    assert not re.search(r"^(CREATE|ALTER|DROP|GRANT|REVOKE|DO)\b", head, re.MULTILINE)


async def test_the_file_bounds_its_lock_and_statement_waits(stages_db):
    """Its DDL must give up rather than queue behind live traffic."""
    connection = await asyncpg.connect(stages_db["dsn"])
    try:
        await connection.execute(_STAGES.read_text(encoding="utf-8"))
        row = await connection.fetchrow(
            "SELECT current_setting('lock_timeout'), current_setting('statement_timeout')"
        )
        assert tuple(row) == ("5s", "5min")
    finally:
        await connection.close()


def _do_block(tag: str) -> str:
    sql = _STAGES.read_text(encoding="utf-8")
    match = re.search(rf"DO \${tag}\$.*?\${tag}\$;", sql, re.DOTALL)
    assert match
    return match.group(0)


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ("ALTER ROLE app_runtime RENAME TO gone", "role app_runtime is missing"),
        ("ALTER ROLE authenticated RENAME TO gone", "role authenticated is missing"),
        *[
            (f"ALTER TABLE {table} RENAME TO gone", "app schema v1 is missing")
            for table in (
                "auth.users",
                "app.courses",
                "app.course_memberships",
                "app.concepts",
                "app.problems",
                "app.problem_attempts",
            )
        ],
        *[
            (
                f"REVOKE SELECT ON {table} FROM PUBLIC, app_runtime, authenticated",
                "lacks SELECT on a policy table",
            )
            for table in ("app.course_memberships", "app.problem_attempts")
        ],
    ],
)
async def test_preconditions_name_what_is_missing(conn, tamper, message):
    await conn.execute(tamper)
    async with _rejected(conn, asyncpg.RaiseError) as caught:
        await conn.execute(_do_block("preconditions"))
    assert message in str(caught.value)


_NO_RLS = "lacks forced RLS"
_BAD_POLICY = "policy is missing or calls has_course_role"
_OVER = "app.stage_attempts is over-granted"
_MIS = "internal stage tables are mis-granted"
_HELPER = "internal.has_course_role(course_id, ARRAY['teacher'])"
# Otherwise app_runtime inherits the grant and its own assertion fires instead.
_ALONE = "REVOKE authenticated FROM app_runtime; "


@pytest.mark.parametrize(
    ("tamper", "message"),
    [
        ("ALTER TABLE app.stage_attempts DISABLE ROW LEVEL SECURITY", _NO_RLS),
        ("ALTER TABLE app.stage_attempts NO FORCE ROW LEVEL SECURITY", _NO_RLS),
        *[
            (f"DROP POLICY stage_attempts__{name} ON app.stage_attempts", _BAD_POLICY)
            for name in ("owner_or_teacher_select", "owner_insert", "owner_update")
        ],
        (
            "DROP POLICY stage_attempts__owner_insert ON app.stage_attempts; "
            "CREATE POLICY stage_attempts__owner_insert ON app.courses "
            "FOR INSERT WITH CHECK (true)",
            _BAD_POLICY,
        ),
        (
            "ALTER POLICY stage_attempts__owner_or_teacher_select ON app.stage_attempts "
            f"USING ({_HELPER})",
            _BAD_POLICY,
        ),
        (
            "ALTER POLICY stage_attempts__owner_insert ON app.stage_attempts "
            f"WITH CHECK ({_HELPER})",
            _BAD_POLICY,
        ),
        *[
            (f"GRANT {privilege} (stage) ON app.stage_attempts TO authenticated", _OVER)
            for privilege in ("SELECT", "INSERT", "UPDATE")
        ],
        *[
            (f"GRANT {privilege} ON app.stage_attempts TO app_runtime", _OVER)
            for privilege in ("UPDATE", "DELETE")
        ],
        ("REVOKE SELECT ON internal.problem_step_scripts FROM app_runtime", _MIS),
        *[
            (f"GRANT {privilege} ON internal.problem_step_scripts TO app_runtime", _MIS)
            for privilege in ("INSERT", "UPDATE", "DELETE")
        ],
        *[
            (f"GRANT {privilege} ON internal.problem_authoring_jobs TO app_runtime", _MIS)
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
        ],
        *[
            (f"{_ALONE}GRANT {privilege} ON internal.{table} TO authenticated", _MIS)
            for table in ("problem_step_scripts", "problem_authoring_jobs")
            for privilege in ("SELECT", "INSERT", "UPDATE", "DELETE")
        ],
    ],
)
async def test_postconditions_reject_a_wrong_catalog(conn, tamper, message):
    await conn.execute(_do_block("postconditions"))  # passes before the tamper
    await conn.execute(tamper)
    async with _rejected(conn, asyncpg.RaiseError) as caught:
        await conn.execute(_do_block("postconditions"))
    assert message in str(caught.value)


# ===========================================================================
# 4. RLS shape.
# ===========================================================================


async def test_rls_is_forced_with_exactly_the_three_policies(conn):
    assert await conn.fetchrow(
        "SELECT relrowsecurity, relforcerowsecurity FROM pg_class "
        "WHERE oid = 'app.stage_attempts'::regclass"
    ) == (True, True)
    rows = await conn.fetch(
        "SELECT policyname, cmd, roles::text[] AS roles, "
        "coalesce(qual, '') || coalesce(with_check, '') AS expr "
        "FROM pg_policies WHERE schemaname = 'app' AND tablename = 'stage_attempts'"
    )
    assert {(r["policyname"], r["cmd"]) for r in rows} == {
        ("stage_attempts__owner_or_teacher_select", "SELECT"),
        ("stage_attempts__owner_insert", "INSERT"),
        ("stage_attempts__owner_update", "UPDATE"),
    }
    for row in rows:
        assert list(row["roles"]) == ["authenticated"]
        assert "has_course_role" not in row["expr"]


# ===========================================================================
# 5. The role matrix on app.stage_attempts.
# ===========================================================================

_COUNT = "SELECT count(*) FROM app.stage_attempts"
_CAS = (
    "UPDATE app.stage_attempts SET practice_rev = practice_rev + 1, updated_at = now() "
    "WHERE attempt_id = $1 AND practice_rev = $2"
)


async def test_owner_inserts_and_compare_and_swaps_own_row(conn, ids):
    await _as(conn, OWNER)
    assert await _insert(conn, "app.stage_attempts", _stage_row(ids)) == "INSERT 0 1"
    assert await conn.execute(_CAS, ids["owner_p1"], 0) == "UPDATE 1"
    assert await conn.execute(_CAS, ids["owner_p1"], 0) == "UPDATE 0"


@pytest.mark.parametrize(
    ("user", "visible"),
    [(OWNER, 1), (TEACHER, 1), (CLASSMATE, 0), (OTHER_TEACHER, 0), (OUTSIDER, 0)],
)
async def test_who_can_read_a_stage_row(conn, ids, user, visible):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _as(conn, user)
    assert await conn.fetchval(_COUNT) == visible


@pytest.mark.parametrize("user", [TEACHER, CLASSMATE, OTHER_TEACHER, OUTSIDER])
async def test_only_the_owner_can_update(conn, ids, user):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _as(conn, user)
    assert await conn.execute(_CAS, ids["owner_p1"], 0) == "UPDATE 0"


@pytest.mark.parametrize("user", [TEACHER, CLASSMATE, OTHER_TEACHER, OUTSIDER])
async def test_nobody_else_can_insert_for_the_owner(conn, ids, user):
    await _as(conn, user)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids))


@pytest.mark.parametrize(
    "overrides",
    [
        # Squatting on a classmate's attempt would hide their grade from the teacher.
        {"user_id": CLASSMATE},
        {"user_id": CLASSMATE, "problem_id": "p2"},
    ],
    ids=["classmates-attempt", "wrong-problem"],
)
async def test_insert_is_bound_to_the_callers_own_attempt(conn, ids, overrides):
    values = {k: ids.get(v, v) for k, v in overrides.items()}
    await _as(conn, CLASSMATE)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, **values))


async def test_insert_cannot_name_someone_else_as_the_rows_user(conn, ids):
    """The attempt, course and problem are the caller's own; only user_id lies."""
    await _as(conn, CLASSMATE)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, "classmate_p1", user_id=OWNER))


async def test_insert_rejects_a_problem_that_is_not_the_attempts(conn, ids):
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, problem_id=ids["p2"]))


async def test_insert_is_bound_to_the_attempts_owner(conn, ids):
    """The teacher can read a student's attempt and must not take its key."""
    await _as(conn, TEACHER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, user_id=TEACHER))


async def test_insert_is_bound_to_the_attempts_course(conn, ids):
    await conn.execute(
        "INSERT INTO app.course_memberships (user_id, course_id, role) VALUES ($1, $2, 'student')",
        OWNER,
        ids["course_b"],
    )
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, course_id=ids["course_b"]))


async def test_a_removed_member_loses_access_to_their_own_rows(conn, ids):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await conn.execute("DELETE FROM app.course_memberships WHERE user_id = $1", OWNER)
    await _as(conn, OWNER)
    assert await conn.fetchval(_COUNT) == 0
    assert await conn.execute(_CAS, ids["owner_p1"], 0) == "UPDATE 0"
    # An UPDATE that reads no column skips the SELECT policy, so only the
    # UPDATE policy can stop this one.
    assert await conn.execute("UPDATE app.stage_attempts SET practice_rev = 1") == "UPDATE 0"
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, "owner_p2"))


async def test_insert_requires_membership_whatever_the_parent_table_allows(conn, ids):
    # The parent's own RLS also hides it from a removed member; switching that off
    # leaves the stage policy's membership clause as the only guard.
    await conn.execute("ALTER TABLE app.problem_attempts DISABLE ROW LEVEL SECURITY")
    await conn.execute("DELETE FROM app.course_memberships WHERE user_id = $1", OWNER)
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids))


async def test_a_teacher_practises_on_their_own_row(conn, ids):
    attempt = await conn.fetchval(
        "INSERT INTO app.problem_attempts "
        "(course_id, user_id, learning_activity_id, problem_id, difficulty) "
        "SELECT course_id, $1, learning_activity_id, problem_id, difficulty "
        "FROM app.problem_attempts WHERE id = $2 RETURNING id",
        TEACHER,
        ids["owner_p1"],
    )
    await _as(conn, TEACHER)
    row = _stage_row(ids, attempt_id=attempt, user_id=TEACHER)
    assert await _insert(conn, "app.stage_attempts", row) == "INSERT 0 1"
    assert await conn.execute(_CAS, attempt, 0) == "UPDATE 1"


# The tables the policies read have RLS of their own, which hides the same rows.
# The two tests below switch it off so each policy clause has to stand alone.
async def _without_other_tables_rls(conn: asyncpg.Connection) -> None:
    for table in ("app.course_memberships", "app.problem_attempts"):
        await conn.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")


@pytest.mark.parametrize("role_left", [None, "observer"])
async def test_access_needs_the_callers_own_student_or_teacher_membership(conn, ids, role_left):
    """Other members' rows, or a role added later, must not open the stage table."""
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _without_other_tables_rls(conn)
    if role_left is None:
        await conn.execute("DELETE FROM app.course_memberships WHERE user_id = $1", OWNER)
    else:
        await conn.execute(
            "ALTER TABLE app.course_memberships DROP CONSTRAINT course_memberships__role__check"
        )
        await conn.execute(
            "UPDATE app.course_memberships SET role = $1 WHERE user_id = $2", role_left, OWNER
        )
    await _as(conn, OWNER)
    assert await conn.fetchval(_COUNT) == 0
    # No WHERE and no column read, so only the UPDATE policy applies.
    assert await conn.execute("UPDATE app.stage_attempts SET practice_rev = 1") == "UPDATE 0"
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "app.stage_attempts", _stage_row(ids, "owner_p2"))


async def test_the_teacher_branch_needs_the_callers_own_teacher_membership(conn, ids):
    """CLASSMATE is a member of a course that has a teacher, and is not that teacher."""
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _without_other_tables_rls(conn)
    await _as(conn, CLASSMATE)
    assert await conn.fetchval(_COUNT) == 0


@pytest.mark.parametrize(
    ("column", "value", "role_in_b"),
    [
        ("user_id", CLASSMATE, None),
        ("course_id", "course_b", None),
        ("course_id", "course_b", "observer"),
    ],
    ids=["another-user", "a-course-they-are-not-in", "a-course-with-another-role"],
)
async def test_an_update_cannot_move_a_row_out_of_reach(conn, ids, column, value, role_in_b):
    """The UPDATE policy's WITH CHECK, should these columns ever become updatable."""
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await conn.execute(f"GRANT UPDATE ({column}) ON app.stage_attempts TO app_runtime")
    await _without_other_tables_rls(conn)
    if role_in_b:
        await conn.execute(
            "ALTER TABLE app.course_memberships DROP CONSTRAINT course_memberships__role__check"
        )
        await conn.execute(
            "INSERT INTO app.course_memberships (user_id, course_id, role) VALUES ($1, $2, $3)",
            OWNER,
            ids["course_b"],
            role_in_b,
        )
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute(f"UPDATE app.stage_attempts SET {column} = $1", ids.get(value, value))


@pytest.mark.parametrize(
    "assignment",
    [
        "attempt_id = attempt_id",
        "started_stage = 3",
        "user_id = user_id",
        "course_id = course_id",
        "problem_id = problem_id",
        "created_at = created_at",
    ],
)
async def test_identity_columns_cannot_be_updated(conn, ids, assignment):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute(f"UPDATE app.stage_attempts SET {assignment}")


_EXAM_ROW = {"stage": 5, "started_stage": 5}
_COMPLETED_ROW = {"practice_completed_at": _AT, "xp_awarded": 5}
# column: (the row it is written on, the new value), legal under every CHECK.
_UPDATABLE: dict[str, tuple[dict[str, Any], Any]] = {
    "stage": ({"stage": 2, "started_stage": 2}, 1),
    "opened_at": ({}, _AT),
    "practice_state": ({}, '{"steps": []}'),
    "practice_rev": ({}, 1),
    "turn_claimed_at": ({}, _AT),
    "practice_completed_at": (_COMPLETED_ROW, datetime(2026, 12, 24, tzinfo=UTC)),
    "xp_awarded": (_COMPLETED_ROW, 10),
    "report": (_EXAM_ROW, '{"score": 1}'),
    "updated_at": ({}, _AT),
}


async def test_app_runtime_can_update_exactly_these_columns(conn):
    rows = await conn.fetch(
        "SELECT attname FROM pg_attribute WHERE attrelid = 'app.stage_attempts'::regclass "
        "AND attnum > 0 AND NOT attisdropped "
        "AND has_column_privilege('app_runtime', attrelid, attnum, 'UPDATE')"
    )
    assert {r["attname"] for r in rows} == set(_UPDATABLE)


@pytest.mark.parametrize("column", _UPDATABLE)
async def test_owner_can_write_each_updatable_column(conn, ids, column):
    row, value = _UPDATABLE[column]
    await _insert(conn, "app.stage_attempts", _stage_row(ids, **row))
    await _as(conn, OWNER)
    status = await conn.execute(
        f"UPDATE app.stage_attempts SET {column} = $1 WHERE attempt_id = $2",
        value,
        ids["owner_p1"],
    )
    assert status == "UPDATE 1"


async def test_delete_is_denied_to_the_owner(conn, ids):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _as(conn, OWNER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute("DELETE FROM app.stage_attempts")


# ===========================================================================
# 6. Teacher anti-join.
# ===========================================================================


async def test_teacher_can_exclude_practice_attempts(conn, ids):
    """Silently filters nothing if the teacher loses SELECT on stage rows."""
    await _insert(conn, "app.stage_attempts", _stage_row(ids, "owner_p1"))
    await _insert(conn, "app.stage_attempts", _stage_row(ids, "owner_p2", stage=5, started_stage=5))
    await _as(conn, TEACHER)
    counted = await conn.fetch(
        "SELECT pa.id FROM app.problem_attempts AS pa WHERE pa.user_id = $1 AND NOT EXISTS ("
        "SELECT 1 FROM app.stage_attempts AS sa WHERE sa.attempt_id = pa.id "
        "AND sa.user_id = pa.user_id AND sa.stage IN (1, 2, 3))",
        OWNER,
    )
    assert {r["id"] for r in counted} == {ids["owner_p2"], ids["owner_p3"]}


# ===========================================================================
# 7. Grants.
# ===========================================================================


async def test_app_runtime_may_only_read_step_scripts(conn, ids):
    await _insert(conn, "internal.problem_step_scripts", _script_row(ids))
    await _as(conn, OWNER)
    assert await conn.fetchval("SELECT count(*) FROM internal.problem_step_scripts") == 1
    for statement in (
        "UPDATE internal.problem_step_scripts SET status = 'unusable'",
        "DELETE FROM internal.problem_step_scripts",
    ):
        async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
            await conn.execute(statement)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "internal.problem_step_scripts", _script_row(ids, problem_id=ids["p2"]))


async def test_app_runtime_cannot_touch_jobs(conn, ids):
    await _as(conn, TEACHER)
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute("SELECT 1 FROM internal.problem_authoring_jobs")
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await _insert(conn, "internal.problem_authoring_jobs", _job_row(ids))


@pytest.mark.parametrize(
    ("table", "allowed"),
    [
        ("app.stage_attempts", {"SELECT", "INSERT"}),
        ("internal.problem_step_scripts", {"SELECT"}),
        ("internal.problem_authoring_jobs", set()),
    ],
)
async def test_app_runtime_holds_exactly_these_table_privileges(conn, table, allowed):
    """Column-level UPDATE is covered separately; TRUNCATE would bypass RLS."""
    held = {
        privilege
        for privilege in (
            "SELECT",
            "INSERT",
            "UPDATE",
            "DELETE",
            "TRUNCATE",
            "REFERENCES",
            "TRIGGER",
        )
        if await conn.fetchval(
            "SELECT has_table_privilege('app_runtime', $1::text, $2)", table, privilege
        )
    }
    assert held == allowed


@pytest.mark.parametrize("role", ["anon", "authenticated"])
@pytest.mark.parametrize(("schema", "table"), _TABLES)
async def test_default_grants_to_client_roles_are_revoked(conn, schema, table, role):
    assert not await conn.fetchval(
        "SELECT has_any_column_privilege($1::text, $2::text, 'SELECT, INSERT, UPDATE, REFERENCES') "
        "OR has_table_privilege($1::text, $2::text, 'DELETE, TRUNCATE, TRIGGER')",
        role,
        f"{schema}.{table}",
    )


@pytest.mark.parametrize(("schema", "table"), _TABLES)
async def test_authenticated_alone_is_denied(conn, schema, table):
    """A stage row decides whether a problem counts as practised."""
    await _as(conn, OWNER, role="authenticated")
    async with _rejected(conn, asyncpg.InsufficientPrivilegeError):
        await conn.execute(f"SELECT 1 FROM {schema}.{table}")
    for privilege in ("SELECT", "INSERT", "UPDATE"):
        assert not await conn.fetchval(
            "SELECT has_any_column_privilege('authenticated', $1::text, $2)",
            f"{schema}.{table}",
            privilege,
        )


# ===========================================================================
# 8. Cascades.
# ===========================================================================


async def test_deleting_an_attempt_removes_its_stage_row(conn, ids):
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await conn.execute("DELETE FROM app.problem_attempts WHERE id = $1", ids["owner_p1"])
    assert await conn.fetchval(_COUNT) == 0


async def test_deleting_a_course_removes_all_stage_data(conn, ids):
    """The RESTRICT on stage_attempts.problem_id must not block course deletion."""
    await _insert(conn, "app.stage_attempts", _stage_row(ids))
    await _insert(conn, "internal.problem_step_scripts", _script_row(ids))
    await _insert(conn, "internal.problem_authoring_jobs", _job_row(ids))
    await conn.execute("DELETE FROM app.courses WHERE id = $1", ids["course_a"])
    for schema, table in _TABLES:
        assert await conn.fetchval(f"SELECT count(*) FROM {schema}.{table}") == 0


async def test_a_problem_with_a_stage_row_cannot_be_deleted(conn, ids):
    problem = ids["unused_problem"]
    await _insert(conn, "app.stage_attempts", _stage_row(ids, problem_id=problem))
    async with _rejected(conn, asyncpg.ForeignKeyViolationError) as caught:
        await conn.execute("DELETE FROM app.problems WHERE id = $1", problem)
    assert caught.value.constraint_name == "stage_attempts_problem_id_fkey"


# Shared with test_apollo_stage_models_postgres.py, which checks create_all.
# c = CASCADE, r = RESTRICT, n = SET NULL.
FOREIGN_KEY_ACTIONS_SQL = """
SELECT c.conrelid::regclass::text AS source, a.attname,
       c.confrelid::regclass::text AS target, c.confdeltype::text AS action
  FROM pg_constraint AS c
  JOIN pg_attribute AS a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1]
 WHERE c.contype = 'f' AND c.conrelid IN (
       'app.stage_attempts'::regclass,
       'internal.problem_step_scripts'::regclass,
       'internal.problem_authoring_jobs'::regclass)
"""
_STAGE, _SCRIPT, _JOB = (f"{schema}.{table}" for schema, table in _TABLES)
FOREIGN_KEY_ACTIONS = {
    (_STAGE, "attempt_id", "app.problem_attempts", "c"),
    (_STAGE, "course_id", "app.courses", "c"),
    (_STAGE, "user_id", "auth.users", "c"),
    (_STAGE, "problem_id", "app.problems", "r"),
    (_SCRIPT, "problem_id", "app.problems", "c"),
    (_SCRIPT, "course_id", "app.courses", "c"),
    (_JOB, "course_id", "app.courses", "c"),
    (_JOB, "concept_id", "app.concepts", "c"),
    (_JOB, "problem_id", "app.problems", "c"),
    (_JOB, "result_problem_id", "app.problems", "n"),
}
# Column defaults other than the timestamps, which the ORM fills client-side.
COLUMN_DEFAULTS = {
    (table, column, default)
    for table, columns in _EXPECTED_COLUMNS.items()
    for column, (_type, _nullable, default) in columns.items()
    if default not in (None, _NOW)
}


async def test_every_foreign_key_has_its_delete_action(conn):
    rows = await conn.fetch(FOREIGN_KEY_ACTIONS_SQL)
    assert {tuple(row) for row in rows} == FOREIGN_KEY_ACTIONS


async def test_teacher_deletes_still_work_with_job_rows(conn, ids):
    """The delete-authored-set and delete-concept routes run on the teacher session."""
    problem = ids["unused_problem"]
    await _insert(conn, "internal.problem_step_scripts", _script_row(ids, problem_id=problem))
    for overrides in (
        {"kind": "step_script", "problem_id": problem, "state": "completed"},
        {"state": "discarded", "concept_id": ids["empty_concept"]},
        {"state": "completed", "result_problem_id": problem, "slot": 1},
    ):
        await _insert(conn, "internal.problem_authoring_jobs", _job_row(ids, **overrides))
    await _as(conn, TEACHER)
    assert await conn.execute("DELETE FROM app.problems WHERE id = $1", problem) == "DELETE 1"
    assert (
        await conn.execute("DELETE FROM app.concepts WHERE id = $1", ids["empty_concept"])
        == "DELETE 1"
    )
    await _owner(conn)
    assert await conn.fetchval("SELECT count(*) FROM internal.problem_step_scripts") == 0
    rows = await conn.fetch("SELECT result_problem_id FROM internal.problem_authoring_jobs")
    assert [r["result_problem_id"] for r in rows] == [None]


# ===========================================================================
# 9 and 10. The queue.
# ===========================================================================


@asynccontextmanager
async def _orm_session(stages_db):
    """One connection inside a rolled-back transaction, as the ORM sees it."""
    engine = create_async_engine(stages_db["url"], poolclass=NullPool)
    try:
        async with engine.connect() as connection:
            transaction = await connection.begin()
            async with AsyncSession(bind=connection, expire_on_commit=False) as session:
                yield session
            await transaction.rollback()
    finally:
        await engine.dispose()


@pytest.mark.parametrize("problem", [None, "p1"])
async def test_enqueue_dedupes_on_one_connection_past_the_generic_plan(stages_db, ids, problem):
    values = _job_row(
        ids,
        kind="step_script" if problem else "problem",
        problem_id=ids[problem] if problem else None,
    )
    statement = insert(ProblemAuthoringJob).values(**values).on_conflict_do_nothing()
    async with _orm_session(stages_db) as session:
        inserted = [(await session.execute(statement)).rowcount for _ in range(8)]
        assert inserted == [1, 0, 0, 0, 0, 0, 0, 0]
        # A finished job frees its slot.
        await session.execute(update(ProblemAuthoringJob).values(state="completed"))
        assert (await session.execute(statement)).rowcount == 1


async def test_two_claimers_get_different_jobs(stages_db, ids):
    claim = (
        "SELECT id FROM internal.problem_authoring_jobs WHERE state = 'queued' "
        "ORDER BY created_at, id FOR UPDATE SKIP LOCKED LIMIT 1"
    )
    first = await asyncpg.connect(stages_db["dsn"])
    second = await asyncpg.connect(stages_db["dsn"])
    try:
        for slot in (0, 1):
            await _insert(first, "internal.problem_authoring_jobs", _job_row(ids, slot=slot))
        async with first.transaction():
            one = await first.fetchval(claim)
            async with second.transaction():
                two = await second.fetchval(claim)
        assert None not in (one, two) and one != two
    finally:
        await first.execute("DELETE FROM internal.problem_authoring_jobs")
        await first.close()
        await second.close()


# ===========================================================================
# The ORM against the real DDL.
# ===========================================================================


async def test_orm_writes_satisfy_the_ddl_as_app_runtime(stages_db, ids):
    async with _orm_session(stages_db) as session:
        await session.execute(text("SET LOCAL ROLE app_runtime"))
        await session.execute(
            text("SELECT set_config('request.jwt.claims', :claims, true)"),
            {"claims": f'{{"sub":"{OWNER}","role":"authenticated"}}'},
        )
        row = StageAttempt(**_stage_row(ids, report=None))
        session.add(row)
        await session.flush()

        def swap(seen: int):
            return (
                update(StageAttempt)
                .where(
                    StageAttempt.attempt_id == ids["owner_p1"],
                    StageAttempt.practice_rev == seen,
                )
                .values(
                    practice_rev=seen + 1,
                    practice_state={"steps": []},
                    opened_at=datetime.now(UTC),
                    report=None,
                )
                .execution_options(synchronize_session=False)
            )

        assert (await session.execute(swap(0))).rowcount == 1
        assert (await session.execute(swap(0))).rowcount == 0
        # None must be SQL NULL: JSON null violates stage_attempts__report__check.
        assert await session.scalar(
            select(StageAttempt.attempt_id).where(StageAttempt.report.is_(None))
        )


# ===========================================================================
# Cutover scripts.
# ===========================================================================


@pytest.mark.parametrize("script", ["reconcile_copy.sql", "remove_legacy_public_schema.sql"])
async def test_cutover_table_count_ignores_the_stage_tables(conn, script):
    sql = (_REPO / "scripts" / "db" / script).read_text(encoding="utf-8")
    match = re.search(r"SELECT count\(\*\) INTO target_count\s+(FROM .*?);", sql, re.DOTALL)
    assert match
    assert await conn.fetchval(f"SELECT count(*) {match.group(1)}") == 28
