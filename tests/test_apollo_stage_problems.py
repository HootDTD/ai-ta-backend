"""The model-written-problem CLI: course guard, commands, preflight and what it prints."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import TypeVar

import pytest
from sqlalchemy import ScalarResult, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine

from apollo.persistence.models import Problem
from apollo.persistence.stage_models import ProblemAuthoringJob
from apollo.stages.authoring import compare, preflight, spend
from apollo.stages.tests import factories
from apollo.tests.test_api_browse import _sqlite_create_all
from database.models import Base
from scripts.apollo_stage_problems import main

_SCHEMA_MAP = {"schema_translate_map": {"app": None, "internal": None}}
_COURSE = 1

_T = TypeVar("_T")


def _engine(url: str) -> AsyncEngine:
    return create_async_engine(url, execution_options=_SCHEMA_MAP)


def _run(url: str, work: Callable[[AsyncSession], Awaitable[_T]]) -> _T:
    async def go() -> _T:
        engine = _engine(url)
        async with AsyncSession(engine, expire_on_commit=False) as db:
            result = await work(db)
            await db.commit()
        await engine.dispose()
        return result

    return asyncio.run(go())


@pytest.fixture
def db_url(tmp_path: Path) -> str:
    """SQLite with course 1 and the tables authoring reads."""
    url = f"sqlite+aiosqlite:///{tmp_path / 'cli.db'}"

    async def build() -> None:
        engine = _engine(url)
        async with engine.begin() as conn:
            await conn.exec_driver_sql(
                "CREATE TABLE courses (id INTEGER PRIMARY KEY, name TEXT, slug TEXT)"
            )
            await conn.exec_driver_sql("INSERT INTO courses VALUES (1, 'Fluids', 'fluids')")
            await conn.run_sync(_sqlite_create_all)
            await conn.run_sync(
                Base.metadata.create_all,
                tables=[Base.metadata.tables["app.tutoring_messages"], *factories.STAGE_TABLES],
            )
        await engine.dispose()

    asyncio.run(build())
    return url


async def _seed(db: AsyncSession) -> tuple[int, int, int]:
    """A concept with one hand-written and one model-written problem: their ids."""
    concept = await factories.make_concept(db, _COURSE)
    hand = await factories.make_problem(db, concept, "hand")
    written = await factories.make_problem(db, concept, "new1", model_written=True)
    return int(concept.id), int(hand.id), int(written.id)


async def _jobs(db: AsyncSession) -> list[ProblemAuthoringJob]:
    return list(await db.scalars(select(ProblemAuthoringJob).order_by(ProblemAuthoringJob.id)))


async def _quarantined(db: AsyncSession) -> set[int]:
    ids: ScalarResult[int] = await db.scalars(
        select(Problem.id).where(Problem.quarantined_at.is_not(None))
    )
    return set(ids)


def _args(url: str, command: str, slug: str = "fluids", course: int = _COURSE) -> list[str]:
    guard = ["--course-id", str(course), "--expect-slug", slug, "--database-url", url]
    return [command, *guard]


@pytest.mark.parametrize(
    ("command", "options"),
    [
        ("enqueue", ["--concept-id", "{concept}", "--difficulty", "intro"]),
        ("list", []),
        ("pull", ["--all-model-written", "--reason", "x"]),
        ("restore", ["--reason", "x"]),
        ("retire-course", []),
        ("preflight", []),
        ("documents", []),
    ],
)
@pytest.mark.parametrize(
    ("course", "slug", "said"),
    [(1, "macro", "has slug 'fluids', expected 'macro'"), (9, "fluids", "does not exist")],
    ids=["slug mismatch", "unknown course"],
)
def test_cli_refuses_wrong_slug_and_writes_nothing(
    db_url: str,
    capsys: pytest.CaptureFixture[str],
    command: str,
    options: list[str],
    course: int,
    slug: str,
    said: str,
) -> None:
    concept_id, _, _ = _run(db_url, _seed)
    options = [option.format(concept=concept_id) for option in options]

    assert main(_args(db_url, command, slug, course) + options) == 2

    assert said in capsys.readouterr().out
    assert _run(db_url, _jobs) == []
    assert _run(db_url, _quarantined) == set()


def test_enqueue_queues_slots_once_and_refuses_a_concept_of_another_course(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    concept_id, _, _ = _run(db_url, _seed)
    enqueue = _args(db_url, "enqueue") + ["--difficulty", "intro", "--count", "2", "--concept-id"]

    assert main(enqueue + ["999"]) == 2
    assert _run(db_url, _jobs) == []
    assert main(enqueue + [str(concept_id)]) == 0
    assert main(enqueue + [str(concept_id)]) == 0

    assert [(job.slot, job.difficulty) for job in _run(db_url, _jobs)] == [
        (0, "intro"),
        (1, "intro"),
    ]
    out = capsys.readouterr().out
    assert "concept 999 is not in course 1; wrote nothing" in out
    assert "queued 2 of 2" in out and "queued 0 of 2" in out


def test_pull_restore_and_retire_commit_and_report_counts(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    _, hand, written = _run(db_url, _seed)
    one = _args(db_url, "pull") + ["--reason", "wrong figure", "--problem-id"]

    assert main(one + ["999"]) == 2
    assert main(one + [str(hand)]) == 0
    assert _run(db_url, _quarantined) == {hand}
    assert main(_args(db_url, "restore") + ["--reason", "wrong figure"]) == 0
    assert _run(db_url, _quarantined) == set()
    assert main(_args(db_url, "pull") + ["--all-model-written", "--reason", "bad"]) == 0
    assert _run(db_url, _quarantined) == {written}
    assert main(_args(db_url, "restore") + ["--reason", "bad", "--problem-id", str(written)]) == 0
    assert main(_args(db_url, "retire-course")) == 0
    assert _run(db_url, _quarantined) == {written}

    out = capsys.readouterr().out
    assert "problem 999 is not in course 1; wrote nothing" in out
    assert "pulled problems=1 sessions_ended=0" in out
    assert "restored problems=1" in out
    assert "retired problems=1 sessions_ended=0 jobs_failed=0" in out


def test_list_shows_model_written_problems_jobs_and_todays_spend(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    concept_id, _, written = _run(db_url, _seed)

    async def thrown_away(db: AsyncSession) -> None:
        db.add(
            ProblemAuthoringJob(
                course_id=_COURSE,
                concept_id=concept_id,
                difficulty="intro",
                kind="problem",
                state="discarded",
                discard_check="leak",
                discard_reason="the answer is in the text",
                llm_cost_usd=Decimal("0.25"),
            )
        )

    _run(db_url, thrown_away)
    assert main(_args(db_url, "list")) == 0
    before = capsys.readouterr().out
    assert main(_args(db_url, "pull") + ["--all-model-written", "--reason", "bad"]) == 0
    capsys.readouterr()
    assert main(_args(db_url, "list")) == 0
    after = capsys.readouterr().out

    assert f"problem {written} new1 concept={concept_id} intro live" in before
    assert f"problem {written} new1 concept={concept_id} intro pulled: bad" in after
    assert "hand" not in before
    assert "discarded" in before and "check=leak" in before
    assert "reason=the answer is in the text" in before and "cost_usd=0.250000" in before
    assert "spent today: 0.250000 USD" in before


def _findings(url: str) -> dict[str, list[tuple[str, str]]]:
    async def read(db: AsyncSession) -> list[preflight.Finding]:
        return await preflight.run_preflight(db, course_id=_COURSE)

    found: dict[str, list[tuple[str, str]]] = {}
    for finding in _run(url, read):
        found.setdefault(finding.name, []).append((finding.status, finding.detail))
    return found


def test_preflight_reports_each_missing_piece_and_never_prints_a_key(
    db_url: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    concept_id, hand, _ = _run(db_url, _seed)
    secrets = ("sk-sentinel-openai", "sentinel-service-role", "sentinel-password")
    monkeypatch.setenv("OPENAI_API_KEY", secrets[0])
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", secrets[1])
    monkeypatch.setenv("NEO4J_PASSWORD", secrets[2])
    for name in ("TABLES_READY", "COURSE_IDS", "AUTHORING_COURSE_IDS"):
        monkeypatch.delenv(f"APOLLO_STAGES_{name}", raising=False)
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", "0.01")

    missing = _findings(db_url)

    for name in ("latch", "course_listed", "daily_cap"):
        assert [status for status, _ in missing[name]] == ["fail"], name
    assert [status for status, _ in missing["authoring_listed"]] == ["info"]
    assert missing["stage_tables"][0][0] == "ok"
    ((status, detail),) = missing["concept_material"]
    assert status == "warn" and "no description" in detail and "examples=" not in detail
    assert missing["pool"] == [
        ("info", f"concept {concept_id} intro: teachable=2 scripted=0 model_written=1")
    ]
    assert main(_args(db_url, "preflight")) == 1

    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "1")
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_COURSE_IDS", "1")
    monkeypatch.setenv("APOLLO_STAGES_AUTHORING_DAILY_USD_CAP", str(spend.worst_case_job()[0]))

    async def script(db: AsyncSession) -> None:
        problem = await db.get(Problem, hand)
        assert problem is not None
        await factories.make_usable_script(db, problem)

    _run(db_url, script)
    assert main(_args(db_url, "preflight")) == 0

    captured = capsys.readouterr()
    assert "fail daily_cap" in captured.out and "ok daily_cap" in captured.out
    seen = captured.out + captured.err + caplog.text
    for secret in (*secrets, db_url):
        assert secret not in seen


def test_preflight_fails_and_reads_no_stage_table_when_the_tables_are_missing(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    async def drop(db: AsyncSession) -> None:
        conn = await db.connection()
        await conn.exec_driver_sql("DROP TABLE problem_authoring_jobs")

    _run(db_url, _seed)
    _run(db_url, drop)

    found = _findings(db_url)

    assert found["stage_tables"] == [("fail", "missing: internal.problem_authoring_jobs")]
    assert "jobs" not in found and "pool" not in found
    assert main(_args(db_url, "preflight")) == 1


def test_preflight_counts_scripts_thin_concepts_and_open_deferred_and_paused_jobs(
    db_url: str,
) -> None:
    async def seed(db: AsyncSession) -> int:
        concept = await factories.make_concept(db, _COURSE)
        concept.description = "Pressure and speed along a streamline."  # type: ignore[assignment]
        problem = await factories.make_problem(db, concept)
        await factories.make_usable_script(db, problem)
        later = datetime.now(UTC) + timedelta(hours=1)
        for slot, (state, error, due) in enumerate(
            [
                ("processing", None, None),
                ("queued", "daily_cap", later),
                ("queued", "concept_paused", later),
                ("completed", None, None),
            ]
        ):
            db.add(
                ProblemAuthoringJob(
                    course_id=_COURSE,
                    concept_id=concept.id,
                    difficulty="intro",
                    kind="problem",
                    slot=slot,
                    state=state,
                    last_error=error,
                    next_attempt_at=due,
                )
            )
        return int(concept.id)

    concept_id = _run(db_url, seed)

    found = _findings(db_url)

    assert found["pool"] == [
        ("info", f"concept {concept_id} intro: teachable=1 scripted=1 model_written=0")
    ]
    ((status, detail),) = found["concept_material"]
    assert status == "warn" and "examples=1" in detail and "description" not in detail
    assert found["jobs"] == [("warn", "open=3 deferred=1 paused=1")]


def test_compare_runs_the_named_writers_without_a_database(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The comparison reads packaged files only, and the writers are the operator's to name."""
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    ran: list[tuple[object, ...]] = []

    async def fake(
        candidates: tuple[compare.Candidate, ...],
        briefs: tuple[compare.BriefSpec, ...],
        *,
        max_usd: Decimal,
        out: Path,
    ) -> list[compare.Result]:
        ran.append((tuple(candidates), briefs, max_usd, out))
        return []

    monkeypatch.setattr(compare, "run_comparison", fake)
    out = tmp_path / "out.jsonl"
    argv = ["compare", "--max-usd", "1.00", "--out", str(out)]

    assert main([*argv, "--candidate", "gpt-6.2-sol:high:32000:420", "--smoke"]) == 0
    assert main([*argv, "--candidate", "gpt-6.3-astra:medium:9000:300"]) == 0

    assert ran == [
        (
            (compare.Candidate("gpt-6.2-sol", "high", 32000, 420.0),),
            compare.SMOKE_BRIEFS,
            Decimal("1.00"),
            out,
        ),
        (
            (compare.Candidate("gpt-6.3-astra", "medium", 9000, 300.0),),
            compare.COMPARISON_BRIEFS,
            Decimal("1.00"),
            out,
        ),
    ]
    assert "briefs were finished by both" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main([*argv, "--candidate", "gpt-6.2-sol:high"])


async def _course_documents(db: AsyncSession) -> None:
    # Only the columns read: the model's JSONB default does not compile on SQLite.
    conn = await db.connection()
    await conn.exec_driver_sql(
        "CREATE TABLE documents (id INTEGER PRIMARY KEY, course_id INTEGER, title TEXT, "
        "metadata JSON)"
    )
    for row in (
        (1, _COURSE, "Lecture 3: the Bernoulli equation", "{}"),
        (2, _COURSE, "hw2_sols.pdf", "{}"),
        (3, _COURSE, "Midterm Answer Key", "{}"),
        (4, _COURSE, "Problem set 4", '{"authored_role": "solution"}'),
        (5, _COURSE, "Keystone species and solvents", "{}"),
        (9, 2, "Other answers", "{}"),
    ):
        await conn.exec_driver_sql("INSERT INTO documents VALUES (?, ?, ?, ?)", row)


def test_documents_lists_every_title_and_marks_the_likely_answer_keys(
    db_url: str, capsys: pytest.CaptureFixture[str]
) -> None:
    """An answer key uploaded as an ordinary document can be quoted to students."""
    _run(db_url, _course_documents)

    assert main(_args(db_url, "documents")) == 0

    lines = [line for line in capsys.readouterr().out.splitlines() if line.startswith("[ ]")]
    assert lines == [
        "[ ]                  1 Lecture 3: the Bernoulli equation",
        "[ ] LOOKS LIKE KEY   2 hw2_sols.pdf",
        "[ ] LOOKS LIKE KEY   3 Midterm Answer Key",
        "[ ] LOOKS LIKE KEY   4 Problem set 4",
        "[ ]                  5 Keystone species and solvents",
    ]
