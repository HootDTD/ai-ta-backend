"""The shared factories on SQLite, where the route tests of later modules run."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _sqlite_create_all
from database.models import Base


async def test_factories_work_on_sqlite() -> None:
    """Every row kind below the course, which SQLite cannot create (JSONB)."""
    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        execution_options={"schema_translate_map": {"app": None, "internal": None}},
    )
    async with engine.begin() as conn:
        await conn.run_sync(_sqlite_create_all)
        await conn.run_sync(
            Base.metadata.create_all,
            tables=[Base.metadata.tables["app.tutoring_messages"], *factories.STAGE_TABLES],
        )
    async with AsyncSession(engine, expire_on_commit=False) as db:
        concept = await factories.make_concept(db, TEST_SPACE_ID)
        problem = await factories.make_problem(db, concept)
        session = await factories.make_session(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)
        attempt = await factories.make_attempt(db, session, problem)
        row = await factories.make_stage_row(db, attempt, 1, opened=True)
        script = await factories.make_usable_script(db, problem)
        message = await factories.make_message(db, session, attempt_id=int(attempt.id))
        assert (row.attempt_id, script.problem_id) == (attempt.id, problem.id)
        assert message.turn_index == 0
    await engine.dispose()
