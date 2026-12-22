"""Registry seeder: which course a subject may be seeded into.

The legacy walk targets ``MIN(app.courses.id)``. A course-pinned subject
(``intermediate_micro`` -> ECON 50) must never ride that walk, must be seeded
only into the course whose slug it is pinned to, and the seeder must never
create a course.
"""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

import pytest
import pytest_asyncio
from sqlalchemy import Column, Integer, MetaData, String, Table, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import scripts.seed_apollo_concept_registry as registry_seed
from apollo.persistence.models import Concept, Problem
from database.models import Base
from scripts.seed_apollo_concept_registry import (
    SeedTargetError,
    _resolve_target_course,
    _scan_registry,
    _select_subjects,
    assert_course_accepts_subject,
    check_course_pin,
    seed,
)

_ECON_SLUG = "econ-50-intermediate-microeconomics"
_OTHER_ID = 1
_ECON_ID = 7
_REAL_REGISTRY = registry_seed._REGISTRY_ROOT
_PINNED_CONCEPTS = 2
_PINNED_PROBLEMS = 5
_SCHEMA_MAP = {"schema_translate_map": {"app": None, "internal": None}}


@pytest.fixture(autouse=True)
def _registry_with_a_pinned_subject(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real pinned pack is private, so a demo subject stands in for it."""
    root = tmp_path_factory.mktemp("registry")
    for name in ("calculus_2", "fluid_mechanics", "macroeconomics"):
        shutil.copytree(_REAL_REGISTRY / name, root / name)
    shutil.copytree(_REAL_REGISTRY / "macroeconomics", root / "intermediate_micro")
    monkeypatch.setattr(registry_seed, "_REGISTRY_ROOT", root)


@pytest_asyncio.fixture
async def db_url(tmp_path: Path):
    """A file-backed SQLite database with two courses and the Apollo tables."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'seed.db'}"
    engine = create_async_engine(url, execution_options=_SCHEMA_MAP)
    courses = Table(
        "courses",
        MetaData(),
        Column("id", Integer, primary_key=True),
        Column("slug", String(200)),
    )
    async with engine.begin() as conn:
        await conn.run_sync(lambda sc: courses.create(sc))
        await conn.run_sync(
            lambda sc: Base.metadata.create_all(
                sc, tables=[cast(Table, Concept.__table__), cast(Table, Problem.__table__)]
            )
        )
        await conn.exec_driver_sql(
            "INSERT INTO courses (id, slug) VALUES (?, ?), (?, ?)",
            (_OTHER_ID, "mgmt-38200", _ECON_ID, _ECON_SLUG),
        )
    await engine.dispose()
    return url


@pytest_asyncio.fixture
async def session(db_url: str):
    engine = create_async_engine(db_url, execution_options=_SCHEMA_MAP)
    maker = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    async with maker() as open_session:
        yield open_session
    await engine.dispose()


async def _counts(session: AsyncSession) -> dict[tuple[int, str], int]:
    rows: Sequence[Any] = (
        await session.execute(
            select(Concept.course_id, Concept.subject_slug, func.count()).group_by(
                Concept.course_id, Concept.subject_slug
            )
        )
    ).all()
    return {(int(course), subject): int(n) for course, subject, n in rows}


# --------------------------------------------------------------------------- #
# target-course resolution
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_bare_walk_resolves_the_lowest_course_id(session: AsyncSession):
    assert await _resolve_target_course(session, subject_slug=None, course_id=None) == _OTHER_ID


@pytest.mark.asyncio
async def test_unpinned_subject_defaults_to_lowest_course_or_takes_an_explicit_one(
    session: AsyncSession,
):
    assert (
        await _resolve_target_course(session, subject_slug="calculus_2", course_id=None)
        == _OTHER_ID
    )
    assert (
        await _resolve_target_course(session, subject_slug="calculus_2", course_id=_OTHER_ID)
        == _OTHER_ID
    )


@pytest.mark.asyncio
async def test_pinned_course_refuses_any_other_subject(session: AsyncSession):
    with pytest.raises(SeedTargetError, match="reserved for subject intermediate_micro"):
        await _resolve_target_course(session, subject_slug="calculus_2", course_id=_ECON_ID)


@pytest.mark.asyncio
async def test_bare_walk_refuses_a_lowest_course_that_is_pinned(session: AsyncSession):
    await session.execute(text("DELETE FROM courses WHERE id = :id"), {"id": _OTHER_ID})
    with pytest.raises(SeedTargetError, match="refusing to seed the unpinned registry"):
        await _resolve_target_course(session, subject_slug=None, course_id=None)
    # An unpinned subject with no course id takes the same default, so the same refusal.
    with pytest.raises(SeedTargetError, match="reserved for subject intermediate_micro"):
        await _resolve_target_course(session, subject_slug="calculus_2", course_id=None)


def test_course_pin_works_both_ways():
    check_course_pin(subject_slug="intermediate_micro", course_id=7, course_slug=_ECON_SLUG)
    check_course_pin(subject_slug="calculus_2", course_id=1, course_slug="mgmt-38200")
    check_course_pin(subject_slug=None, course_id=1, course_slug=None)
    with pytest.raises(SeedTargetError, match="pinned to course"):
        check_course_pin(subject_slug="intermediate_micro", course_id=1, course_slug="mgmt-38200")
    with pytest.raises(SeedTargetError, match="pinned to course"):
        check_course_pin(subject_slug="intermediate_micro", course_id=99, course_slug=None)
    with pytest.raises(SeedTargetError, match="reserved for subject"):
        check_course_pin(subject_slug="macroeconomics", course_id=7, course_slug=_ECON_SLUG)


@pytest.mark.parametrize(
    "spelling", ["Intermediate-Micro", " intermediate_micro ", "INTERMEDIATE_MICRO"]
)
def test_course_pin_ignores_how_the_subject_is_spelled(spelling: str):
    with pytest.raises(SeedTargetError, match="pinned to course"):
        check_course_pin(subject_slug=spelling, course_id=1, course_slug="mgmt-38200")
    check_course_pin(subject_slug=spelling, course_id=7, course_slug=_ECON_SLUG)


@pytest.mark.asyncio
async def test_other_subjects_already_in_the_pinned_course_are_reported(
    session: AsyncSession, caplog: pytest.LogCaptureFixture
):
    resolve = _resolve_target_course(session, subject_slug="intermediate_micro", course_id=_ECON_ID)
    with caplog.at_level("WARNING", logger=registry_seed.__name__):
        assert await resolve == _ECON_ID
    assert "seed_target_course_holds_other_subjects" not in caplog.text

    session.add(
        Concept(
            course_id=_ECON_ID,
            subject_slug="uploaded_notes",
            subject_display_name="Uploaded notes",
            slug="elasticity",
            display_name="Elasticity",
        )
    )
    await session.flush()
    with caplog.at_level("WARNING", logger=registry_seed.__name__):
        assert (
            await _resolve_target_course(
                session, subject_slug="intermediate_micro", course_id=_ECON_ID
            )
            == _ECON_ID
        )
    assert "seed_target_course_holds_other_subjects" in caplog.text
    assert "uploaded_notes" in caplog.text


@pytest.mark.asyncio
async def test_course_id_seeders_share_the_pin_check(session: AsyncSession):
    await assert_course_accepts_subject(
        session, subject_slug="intermediate_micro", course_id=_ECON_ID
    )
    await assert_course_accepts_subject(session, subject_slug="calculus_2", course_id=_OTHER_ID)
    # A course that does not exist is the caller's own write to reject.
    await assert_course_accepts_subject(session, subject_slug="calculus_2", course_id=99)
    with pytest.raises(SeedTargetError, match="pinned to course"):
        await assert_course_accepts_subject(
            session, subject_slug="intermediate_micro", course_id=_OTHER_ID
        )
    with pytest.raises(SeedTargetError, match="reserved for subject"):
        await assert_course_accepts_subject(session, subject_slug="calculus_2", course_id=_ECON_ID)


@pytest.mark.asyncio
async def test_bare_walk_with_no_course_at_all_is_refused(session: AsyncSession):
    await session.execute(text("DELETE FROM courses"))
    with pytest.raises(SeedTargetError, match="seed a course before"):
        await _resolve_target_course(session, subject_slug=None, course_id=None)


@pytest.mark.asyncio
async def test_course_id_without_subject_is_refused(session: AsyncSession):
    with pytest.raises(SeedTargetError, match="needs --subject-slug"):
        await _resolve_target_course(session, subject_slug=None, course_id=_ECON_ID)


@pytest.mark.asyncio
async def test_pinned_subject_requires_a_course_id(session: AsyncSession):
    with pytest.raises(SeedTargetError, match="pinned to course"):
        await _resolve_target_course(session, subject_slug="intermediate_micro", course_id=None)


@pytest.mark.asyncio
async def test_pinned_subject_refuses_a_course_with_another_slug(session: AsyncSession):
    with pytest.raises(SeedTargetError, match="mgmt-38200"):
        await _resolve_target_course(
            session, subject_slug="intermediate_micro", course_id=_OTHER_ID
        )


@pytest.mark.asyncio
async def test_missing_course_is_refused_not_created(session: AsyncSession):
    with pytest.raises(SeedTargetError, match="does not exist"):
        await _resolve_target_course(session, subject_slug="intermediate_micro", course_id=99)
    course_ids: Sequence[int] = (
        (await session.execute(select(registry_seed.Course.id))).scalars().all()
    )
    assert sorted(course_ids) == [_OTHER_ID, _ECON_ID]


@pytest.mark.asyncio
async def test_pinned_subject_accepts_its_own_course(session: AsyncSession):
    assert (
        await _resolve_target_course(session, subject_slug="intermediate_micro", course_id=_ECON_ID)
        == _ECON_ID
    )


# --------------------------------------------------------------------------- #
# subject selection
# --------------------------------------------------------------------------- #
def test_bare_walk_leaves_pinned_subjects_out():
    subjects = {entry[0] for entry in _select_subjects(_scan_registry(), None)}
    assert "intermediate_micro" not in subjects
    assert {"calculus_2", "fluid_mechanics", "macroeconomics"} <= subjects


def test_named_subject_selects_only_that_subject():
    selected = _select_subjects(_scan_registry(), "intermediate_micro")
    assert {entry[0] for entry in selected} == {"intermediate_micro"}
    assert len(selected) == _PINNED_CONCEPTS
    assert sum(len(entry[3]) for entry in selected) == _PINNED_PROBLEMS


def test_unknown_subject_is_refused():
    with pytest.raises(SeedTargetError, match="no concepts on disk"):
        _select_subjects(_scan_registry(), "no_such_subject")


# --------------------------------------------------------------------------- #
# end to end
# --------------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_pinned_subject_lands_only_in_its_course(db_url: str, session: AsyncSession):
    stats = await seed(db_url, subject_slug="intermediate_micro", course_id=_ECON_ID)
    assert stats["concepts"] == _PINNED_CONCEPTS
    assert stats["problems"] == _PINNED_PROBLEMS

    assert await _counts(session) == {(_ECON_ID, "intermediate_micro"): _PINNED_CONCEPTS}
    problems = (await session.execute(select(Problem))).scalars().all()
    assert len(problems) == _PINNED_PROBLEMS
    assert {int(p.course_id) for p in problems} == {_ECON_ID}
    assert {int(p.tier) for p in problems} == {2}
    concepts = (await session.execute(select(Concept))).scalars().all()
    # the live parser uses this column verbatim and has no fallback
    assert all("{{concept_name}}" in c.parser_prompt_template for c in concepts)
    assert all(c.canonical_symbols for c in concepts)


@pytest.mark.asyncio
async def test_reseeding_the_pinned_subject_adds_no_rows(db_url: str, session: AsyncSession):
    await seed(db_url, subject_slug="intermediate_micro", course_id=_ECON_ID)
    await seed(db_url, subject_slug="intermediate_micro", course_id=_ECON_ID)
    assert await _counts(session) == {(_ECON_ID, "intermediate_micro"): _PINNED_CONCEPTS}
    assert (
        await session.execute(select(func.count()).select_from(Problem))
    ).scalar_one() == _PINNED_PROBLEMS


@pytest.mark.asyncio
async def test_wrong_course_writes_nothing(db_url: str, session: AsyncSession):
    with pytest.raises(SeedTargetError):
        await seed(db_url, subject_slug="intermediate_micro", course_id=_OTHER_ID)
    assert await _counts(session) == {}


@pytest.mark.asyncio
async def test_bare_walk_never_seeds_the_pinned_subject(db_url: str, session: AsyncSession):
    await seed(db_url)
    counts = await _counts(session)
    assert counts, "the legacy walk must still seed the unpinned subjects"
    assert {course for course, _ in counts} == {_OTHER_ID}
    assert "intermediate_micro" not in {subject for _, subject in counts}


@pytest.mark.asyncio
async def test_dry_run_rolls_back(db_url: str, session: AsyncSession):
    stats = await seed(db_url, dry_run=True, subject_slug="intermediate_micro", course_id=_ECON_ID)
    assert stats["problems"] == _PINNED_PROBLEMS
    assert await _counts(session) == {}


@pytest.mark.asyncio
async def test_lowest_course_pinned_seeds_nothing(db_url: str, session: AsyncSession):
    await session.execute(text("DELETE FROM courses WHERE id = :id"), {"id": _OTHER_ID})
    await session.commit()
    with pytest.raises(SeedTargetError, match="reserved for subject"):
        await seed(db_url)
    assert await _counts(session) == {}


@pytest.mark.asyncio
async def test_unknown_subject_is_refused_before_a_connection_is_opened(monkeypatch):
    def _no_engine(*args, **kwargs):
        raise AssertionError("no engine should be created for an unknown subject")

    monkeypatch.setattr(registry_seed, "create_async_engine", _no_engine)
    with pytest.raises(SeedTargetError, match="no concepts on disk"):
        await seed("sqlite+aiosqlite:///unused.db", subject_slug="no_such_subject")


def test_cli_reports_a_refused_target_with_exit_code_two(db_url: str, capsys):
    code = registry_seed.main(
        ["--database-url", db_url, "--subject-slug", "intermediate_micro", "--course-id", "1"]
    )
    assert code == 2
    assert "pinned to course" in capsys.readouterr().err


def test_no_pinned_course_pack_is_in_the_public_repository():
    for slug in registry_seed._COURSE_PINNED_SUBJECTS:
        assert not (_REAL_REGISTRY / slug).exists()
