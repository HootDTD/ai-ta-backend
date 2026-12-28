"""The stage block on GET /apollo/problems (contracts 5.3 and 5.4 as amended)."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID, TEST_USER_ID_2
from apollo.handlers.browse import handle_list_problems
from apollo.hoot_bridge.session_init import init_session_direct
from apollo.persistence.models import Concept, Problem, ProblemAttempt
from apollo.stages import exam, practice, topup_hook
from apollo.stages.tests import factories

_ITEM_KEYS = {"id", "difficulty", "problem_text", "attempted", "grade"}
_GENERATED_ONLY = "APOLLO_STAGES_GENERATED_PRACTICE_ONLY_COURSE_IDS"


def _serve(
    monkeypatch: pytest.MonkeyPatch, practice_stages: tuple[int, ...], exam_stages: tuple[int, ...]
) -> None:
    monkeypatch.setattr(practice, "SERVED_STAGES", practice_stages)
    monkeypatch.setattr(exam, "SERVED_STAGES", exam_stages)


@pytest.fixture(autouse=True)
def _course_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    _serve(monkeypatch, (1, 2, 3), (5,))


@pytest.fixture
def topup(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    spy = AsyncMock(return_value=False)
    monkeypatch.setattr(topup_hook, "request_topup", spy)
    return spy


@dataclass
class _Env:
    db: AsyncSession
    concept: Concept

    async def problem(
        self,
        code: str,
        difficulty: str = "intro",
        *,
        scripted: bool = True,
        concept: Concept | None = None,
        **kwargs: Any,
    ) -> Problem:
        problem = await factories.make_problem(
            self.db, concept or self.concept, code, difficulty, **kwargs
        )
        if scripted:
            await factories.make_usable_script(self.db, problem)
        return problem

    async def attempt(
        self,
        problem: Problem,
        stage: int | None = None,
        *,
        score: int | None = None,
        opened: bool = False,
        completed: bool = False,
        live: bool = False,
    ) -> ProblemAttempt:
        """``score`` grades it; ``live`` leaves its session active."""
        session = await factories.make_session(
            self.db,
            user_id=TEST_USER_ID,
            course_id=TEST_SPACE_ID,
            concept_id=int(problem.concept_id),
            status="active" if live else "ended",
        )
        attempt = await factories.make_attempt(
            self.db,
            session,
            problem,
            result=None if score is None else "graded",
            diagnostic_report=None if score is None else factories.graded_report(score),
        )
        if stage is not None:
            await factories.make_stage_row(
                self.db, attempt, stage, opened=opened, completed=completed
            )
        return attempt

    async def listing(self, difficulty: str | None = None) -> dict[str, Any]:
        return await handle_list_problems(
            self.db,
            user_id=TEST_USER_ID,
            search_space_id=TEST_SPACE_ID,
            concept_id=int(self.concept.id),
            difficulty=difficulty,
        )

    async def stages(self, difficulty: str | None = None) -> dict[str, Any]:
        block: dict[str, Any] = (await self.listing(difficulty))["stages"]
        return block


@pytest.fixture
async def env() -> AsyncIterator[_Env]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as db:
        yield _Env(db, await factories.make_concept(db, TEST_SPACE_ID))
    await engine.dispose()


def _grade(score: int, letter: str, band: str) -> dict[str, Any]:
    return {"score": score, "letter": letter, "band": band, "feedback": "Good start."}


async def test_payload_matches_the_contract_shape(env: _Env) -> None:
    walked = await env.problem("p01")
    taught = await env.problem("p02", scripted=False)
    live = await env.problem("p03")
    harder = await env.problem("p04", "hard")
    await env.attempt(harder, score=30)
    recapped = await env.attempt(walked, 1, completed=True)
    await env.attempt(taught, score=90)
    current = await env.attempt(live, 2, live=True)

    listing = await env.listing("intro")

    assert listing["stages"] == {
        "available": [1, 2, 3, 4, 5],
        "recommended": {
            "stage": 5,
            "reason_code": "apollo_advanced",
            "reason": "You got Advanced on your last problem.",
            "harder": False,
        },
        # Concept-wide: the hard attempt's stage 4 counts too.
        "finished": [1, 4],
        "offered": {
            "1": ["p01", "p03"],
            "2": ["p01", "p03"],
            "3": ["p01", "p03"],
            "4": ["p01", "p02", "p03"],
            "5": ["p01", "p02", "p03"],
        },
        "done": {"p01": [1], "p02": [4]},
        "started": {"p03": [2]},
        "grades": {"4": {"p02": _grade(90, "A", "advanced")}, "5": {}},
        "empty": {},
        "sessions": {"p01": {"1": recapped.session_id}},
        "resume": {
            "session_id": current.session_id,
            "stage": 2,
            "problem_id": "p03",
            "concept_id": env.concept.id,
            "difficulty": "intro",
        },
    }
    assert [set(item) for item in listing["problems"]] == [_ITEM_KEYS] * 3


@pytest.mark.parametrize(
    "served, available",
    [(((), ()), [4]), (((1, 2, 3), (5,)), [1, 2, 3, 4, 5])],
)
async def test_available_follows_served_stages(
    env: _Env,
    monkeypatch: pytest.MonkeyPatch,
    served: tuple[tuple[int, ...], tuple[int, ...]],
    available: list[int],
) -> None:
    _serve(monkeypatch, *served)
    # No script and held back from the graded stages: every stage comes up empty.
    monkeypatch.setenv(_GENERATED_ONLY, str(TEST_SPACE_ID))
    await env.problem("p01", scripted=False, model_written=True)

    block = await env.stages()

    keys = [str(stage) for stage in available]
    assert block["available"] == available
    assert list(block["offered"]) == keys
    assert list(block["empty"]) == keys
    assert block["recommended"]["stage"] in available


@pytest.mark.parametrize("latch", ["", "1"])
async def test_no_stages_key_when_course_is_off(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock, latch: str
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", latch)
    if latch:
        monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID + 1))
    else:
        monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", "")
    await env.problem("p01")

    assert set(await env.listing()) == {"problems"}
    topup.assert_not_awaited()


async def test_latch_on_course_unlisted_has_no_stages_key(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("APOLLO_STAGES_COURSE_IDS")
    await env.problem("p01")

    assert set(await env.listing()) == {"problems"}


async def test_exam_grade_never_shows_under_teach_apollo(env: _Env) -> None:
    examined = await env.problem("p01")
    both = await env.problem("p02")
    await env.attempt(examined, 5, score=30)
    await env.attempt(both, score=90)
    await env.attempt(both, 5, score=30)

    block = await env.stages()

    assert block["grades"] == {
        "4": {"p02": _grade(90, "A", "advanced")},
        "5": {
            "p01": _grade(30, "D", "beginner"),
            "p02": _grade(30, "D", "beginner"),
        },
    }
    assert block["done"] == {"p01": [5], "p02": [4, 5]}


@pytest.mark.parametrize("queued", [False, True])
async def test_empty_stage_carries_reason_and_other_difficulties(
    env: _Env, topup: AsyncMock, queued: bool
) -> None:
    topup.return_value = queued
    unscripted = await env.problem("p01", scripted=False)
    await env.problem("p02", "hard")
    await env.attempt(unscripted, 1, opened=True)

    block = await env.stages("intro")
    empty = block["empty"]
    assert block["offered"]["4"] == block["offered"]["5"] == ["p01"]
    assert block["started"] == {"p01": [1]}
    assert block["done"] == {}
    more = " New ones are being written." if queued else ""

    def _entry(code: str, sentence: str) -> dict[str, Any]:
        return {
            "reason_code": code,
            "reason": sentence + more,
            "topup_queued": queued,
            "other_difficulties": ["hard"],
        }

    no_script = _entry("no_script", "Hoot has no steps ready for these problems yet.")
    assert empty == {"1": no_script, "2": no_script, "3": no_script}

    nothing = (await env.stages("standard"))["empty"]["4"]
    assert nothing == {
        **_entry("no_problems", "There are no problems to choose from here yet."),
        "other_difficulties": ["intro", "hard"],
    }


async def test_practice_only_course_says_why_graded_stages_are_empty(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock
) -> None:
    monkeypatch.setenv(_GENERATED_ONLY, str(TEST_SPACE_ID))
    await env.problem("p01", model_written=True)

    block = await env.stages()

    assert block["offered"]["1"] == ["p01"]
    assert block["empty"]["4"] == {
        "reason_code": "generated_practice_only",
        "reason": "The problems here are for practice only.",
        "topup_queued": False,
        "other_difficulties": [],
    }


async def test_practice_only_course_promises_nothing_new_to_the_graded_stages(
    env: _Env, monkeypatch: pytest.MonkeyPatch, topup: AsyncMock
) -> None:
    """A top-up writes practice-only problems, so only stages 1 to 3 can gain one."""
    monkeypatch.setenv(_GENERATED_ONLY, str(TEST_SPACE_ID))
    topup.return_value = True
    await env.problem("p01", model_written=True)

    practice_only = (await env.stages())["empty"]
    nothing_yet = (await env.stages("standard"))["empty"]

    for stage in ("4", "5"):
        for empty, sentence in (
            (practice_only[stage], "The problems here are for practice only."),
            (nothing_yet[stage], "There are no problems to choose from here yet."),
        ):
            assert (empty["reason"], empty["topup_queued"]) == (sentence, False)
    for stage in ("1", "2", "3"):
        assert nothing_yet[stage]["reason"].endswith(" New ones are being written.")
        assert nothing_yet[stage]["topup_queued"] is True


@pytest.mark.parametrize(
    "case, present",
    [
        ("live", True),
        ("other_concept", True),
        ("ended", False),
        ("finished", False),
        ("graded", False),
        ("teach_apollo", False),
        ("withdrawn", False),
    ],
)
async def test_resume_present_only_for_a_live_unfinished_stage_session(
    env: _Env, case: str, present: bool
) -> None:
    await env.problem("p01")
    concept = env.concept
    if case == "other_concept":
        concept = await factories.make_concept(env.db, TEST_SPACE_ID)
    problem = await env.problem("p09", concept=concept, quarantined=case == "withdrawn")
    stage = {"graded": 5, "teach_apollo": None}.get(case, 1)
    await env.attempt(
        problem,
        stage,
        live=case != "ended",
        completed=case == "finished",
        score=80 if case == "graded" else None,
    )

    block = await env.stages()

    assert ("resume" in block) is present
    if present:
        assert block["resume"]["concept_id"] == concept.id


@pytest.mark.parametrize(("stage", "present"), [(1, False), (2, False), (3, False), (5, True)])
async def test_resume_leaves_out_a_practice_session_with_no_usable_script(
    env: _Env, stage: int, present: bool, caplog: pytest.LogCaptureFixture
) -> None:
    """Every turn of such a session is refused. The problem itself can still be
    started where it is offered: the Exam."""
    problem = await env.problem("p09", scripted=False)
    await env.attempt(problem, stage, live=True)
    caplog.set_level(logging.DEBUG, logger="apollo.stages.picker")

    block = await env.stages()

    assert ("resume" in block) is present
    assert f"resume={present}" in caplog.text  # the log says what was sent
    assert block["offered"]["1"] == [] and block["offered"]["5"] == ["p09"]
    started = await init_session_direct(
        db=env.db,
        user_id=TEST_USER_ID,
        search_space_id=TEST_SPACE_ID,
        concept_id=int(env.concept.id),
        difficulty="intro",
        problem_id="p09",
        stage=5,
    )
    assert started["stage"] == 5


@pytest.mark.parametrize("difficulty", [None, "intro"])
async def test_topup_requested_once_and_failure_is_swallowed(
    env: _Env, topup: AsyncMock, difficulty: str | None
) -> None:
    topup.side_effect = RuntimeError("queue is down")
    await env.problem("p01", scripted=False)

    block = await env.stages(difficulty)

    topup.assert_awaited_once_with(
        course_id=TEST_SPACE_ID,
        concept_id=env.concept.id,
        difficulty=difficulty,
        user_id=TEST_USER_ID,
    )
    assert block["empty"]["1"]["topup_queued"] is False


async def test_session_is_listed_under_the_level_it_finished_at(env: _Env) -> None:
    """A drop-down lowers the stored level; ``done`` and ``sessions`` follow it."""
    problem = await env.problem("p01")
    session = await factories.make_session(
        env.db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, status="ended"
    )
    attempt = await factories.make_attempt(env.db, session, problem)
    await factories.make_stage_row(env.db, attempt, 1, started_stage=3, completed=True)

    block = await env.stages()

    assert block["done"] == {"p01": [1]}
    assert block["sessions"] == {"p01": {"1": session.id}}


async def test_sessions_follow_the_difficulty_and_todays_pool(env: _Env) -> None:
    easy = await env.attempt(await env.problem("p01"), 1, completed=True)
    hard = await env.attempt(await env.problem("p02", "hard"), 5, score=80)
    await env.attempt(await env.problem("p03", quarantined=True), 1, completed=True)

    assert (await env.stages("intro"))["sessions"] == {"p01": {"1": easy.session_id}}
    assert (await env.stages())["sessions"] == {
        "p01": {"1": easy.session_id},
        "p02": {"5": hard.session_id},
    }


@pytest.mark.parametrize(
    "user_id, course_id",
    [(TEST_USER_ID_2, TEST_SPACE_ID), (TEST_USER_ID, TEST_SPACE_ID + 1)],
    ids=["another student", "another course"],
)
async def test_no_one_elses_session_is_listed(env: _Env, user_id: str, course_id: int) -> None:
    problem = await env.problem("p01")
    session = await factories.make_session(
        env.db, user_id=user_id, course_id=course_id, status="ended"
    )
    attempt = await factories.make_attempt(env.db, session, problem)
    await factories.make_stage_row(env.db, attempt, 1, completed=True)

    assert (await env.stages())["sessions"] == {}


def _keys(value: Any) -> set[str]:
    if isinstance(value, dict):
        return set(value).union(*(_keys(item) for item in value.values()))
    if isinstance(value, list):
        return set().union(*(_keys(item) for item in value))
    return set()


async def test_payload_leaks_no_solution_fields(env: _Env) -> None:
    written = await env.problem("p01", model_written=True)
    await env.attempt(written, score=70)
    recapped = await env.attempt(written, 1, completed=True)

    listing = await env.listing()

    forbidden = {"reference_solution", "given_values", "target_unknown", "provenance"}
    forbidden |= {"solution_source", "script", "solution_fingerprint", "script_sha"}
    assert not _keys(listing) & forbidden
    assert "F = m*a" not in json.dumps(listing)
    assert set(listing["problems"][0]) == _ITEM_KEYS
    # Ids only: nothing else about a session is sent.
    assert listing["stages"]["sessions"] == {"p01": {"1": recapped.session_id}}
    assert type(listing["stages"]["sessions"]["p01"]["1"]) is int
