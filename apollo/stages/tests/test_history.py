"""A student's stage history (contracts 5.2)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from hypothesis import given
from hypothesis import strategies as st
from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID, TEST_USER_ID_2
from apollo.stages.history import (
    HistoryRow,
    ProblemHistory,
    ResumableSession,
    fold_history,
    load_stage_history,
    practised_problem_ids,
)
from apollo.stages.recommendation import FinishedAttempt
from apollo.stages.tests import factories

_NOW = datetime(2026, 12, 24, tzinfo=UTC)


def _row(
    attempt_id: int,
    *,
    problem_id: int = 7,
    stage: int | None = None,
    result: str | None = None,
    report: Any = None,
    opened: bool = False,
    completed: bool = False,
    summary: dict[str, int] | None = None,
    pulled: bool = False,
    status: str = "ended",
    current_problem_id: int | None = None,
) -> HistoryRow:
    return HistoryRow(
        attempt_id=attempt_id,
        session_id=100 + attempt_id,
        problem_id=problem_id,
        result=result,
        diagnostic_report=report,
        stage=stage,
        opened_at=_NOW if opened else None,
        practice_completed_at=_NOW if completed else None,
        practice_state=None if stage is None else ({"summary": summary} if summary else {}),
        concept_id=3,
        difficulty="standard",
        problem_code=f"p{problem_id:02d}",
        quarantined_at=_NOW if pulled else None,
        session_status=status,
        current_problem_id=problem_id if current_problem_id is None else current_problem_id,
    )


def test_legacy_graded_attempt_counts_as_stage_4() -> None:
    history = fold_history([_row(1, result="graded", report=factories.graded_report(90))])

    problem = history.problems[7]
    assert problem.finished == {4}
    assert problem.grades[4]["band"] == "advanced"
    assert history.finished_by_concept == {3: {4}}
    assert history.latest_finished[3] == FinishedAttempt(1, 4, "advanced", None)


def test_unfinished_and_abandoned_attempts_are_started_not_finished() -> None:
    history = fold_history(
        [
            _row(1, result="abandoned"),
            _row(2, stage=1, opened=True),
            _row(3, stage=2),
            _row(4, stage=5),
            _row(5, problem_id=8, stage=1, completed=True, opened=True),
            _row(6, problem_id=8, stage=1, opened=True),
        ]
    )

    assert history.problems[7] == ProblemHistory(
        finished=frozenset(),
        started=frozenset({1, 2, 4, 5}),
        practised=True,
        grades={},
    )
    # A finished stage is not also "started" by a later repeat.
    repeated = history.problems[8]
    assert (repeated.finished, repeated.started) == ({1}, set())
    assert history.latest_finished[3].attempt_id == 5


def test_a_practice_stage_that_was_never_opened_is_not_practised() -> None:
    history = fold_history([_row(1, stage=1), _row(2, problem_id=8, stage=5, result="graded")])

    assert not history.problems[7].practised
    assert not history.problems[8].practised


def test_latest_finished_is_the_highest_attempt_id_with_its_summary() -> None:
    summary = {"steps_total": 3, "shown": 0, "hinted_or_retried": 1}
    history = fold_history(
        [
            _row(1, result="graded", report=factories.graded_report(30)),
            _row(2, problem_id=8, stage=2, completed=True, opened=True, summary=summary),
            _row(3, problem_id=9, stage=3, opened=True),
        ]
    )

    assert history.latest_finished == {3: FinishedAttempt(2, 2, None, summary)}
    assert history.finished_by_concept == {3: {2, 4}}


def test_grades_are_kept_per_graded_stage_with_browse_tie_rule() -> None:
    first = {**factories.graded_report(90), "narrative": "First."}
    second = {**factories.graded_report(90), "narrative": "Second."}
    history = fold_history(
        [
            _row(1, result="graded", report=first),
            _row(2, result="graded", report=second),
            _row(3, result="graded", report=factories.graded_report(40)),
            _row(4, stage=5, result="graded", report=factories.graded_report(60)),
            _row(5, stage=5, result="graded", report={"narrative": "no score"}),
        ]
    )

    grades = history.problems[7].grades
    assert set(grades) == {4, 5}
    assert (grades[4]["score"], grades[4]["feedback"]) == (90, "Second.")
    assert grades[5]["score"] == 60
    # The malformed report still finishes its stage, with no grade of its own.
    assert history.latest_finished[3] == FinishedAttempt(5, 5, None, None)
    assert history.problems[7].finished == {4, 5}


def test_pulled_problem_keeps_its_finished_marks() -> None:
    history = fold_history(
        [_row(1, stage=1, completed=True, opened=True, pulled=True)],
    )

    assert history.problems[7].finished == {1}
    assert history.problems[7].practised
    assert history.finished_by_concept == {3: {1}}


def test_an_attempt_on_a_deleted_problem_counts_toward_no_concept() -> None:
    gone = _row(1, stage=2, status="active", completed=True)._replace(
        concept_id=None, difficulty=None, problem_code=None
    )

    history = fold_history([gone])

    assert history.problems[7].finished == {2}
    assert (history.latest_finished, history.finished_by_concept, history.resumable) == (
        {},
        {},
        None,
    )


@pytest.mark.parametrize(
    ("rows", "resumable"),
    [
        pytest.param(
            [_row(1, stage=2, status="active", opened=True)],
            ResumableSession(101, 2, "p07", 3, "standard"),
            id="open practice",
        ),
        pytest.param(
            [_row(1, stage=5, status="active")],
            ResumableSession(101, 5, "p07", 3, "standard"),
            id="open exam",
        ),
        pytest.param([_row(1, status="active")], None, id="stage 4"),
        pytest.param([_row(1, stage=2, status="ended")], None, id="ended"),
        pytest.param([_row(1, stage=2, status="active", completed=True)], None, id="finished"),
        pytest.param([_row(1, stage=5, status="active", result="graded")], None, id="graded"),
        pytest.param([_row(1, stage=2, status="active", pulled=True)], None, id="withdrawn"),
        pytest.param(
            [_row(1, stage=2, status="active", current_problem_id=8)],
            None,
            id="not the current problem",
        ),
        pytest.param(
            [_row(1, stage=2, status="active"), _row(2, status="active")],
            None,
            id="a later attempt without a row is current",
        ),
    ],
)
def test_resumable_excludes_stage_4_finished_ended_and_withdrawn(
    rows: list[HistoryRow], resumable: ResumableSession | None
) -> None:
    assert fold_history(rows).resumable == resumable


def test_the_latest_finished_session_of_a_level_wins() -> None:
    history = fold_history(
        [
            _row(1, stage=2, opened=True, completed=True),
            _row(2, stage=5, result="graded"),
            _row(3, stage=2, opened=True, completed=True),
            _row(4, stage=2, opened=True, status="active"),
        ]
    )

    assert history.problems[7].sessions == {2: 103, 5: 102}


def test_an_unfinished_session_is_never_listed() -> None:
    history = fold_history(
        [_row(1, stage=1, opened=True), _row(2, stage=5), _row(3, result="abandoned")]
    )

    assert history.problems[7].sessions == {}


def test_a_teach_apollo_session_is_never_listed() -> None:
    """Its snapshot has no report, so it would reopen as a closed chat."""
    history = fold_history([_row(1, result="graded", report=factories.graded_report(90))])

    assert history.problems[7].finished == {4}
    assert history.problems[7].sessions == {}


def test_a_session_that_has_moved_to_another_problem_is_not_listed() -> None:
    history = fold_history(
        [
            _row(1, stage=1, opened=True, completed=True),
            _row(2, stage=1, opened=True, completed=True, current_problem_id=8),
        ]
    )

    assert history.problems[7].sessions == {1: 101}


@st.composite
def _histories(draw: st.DrawFn) -> list[HistoryRow]:
    count = draw(st.integers(0, 8))
    return [
        _row(
            attempt_id,
            problem_id=draw(st.integers(1, 3)),
            stage=draw(st.sampled_from([None, 1, 2, 3, 5])),
            result=draw(st.sampled_from([None, "graded", "abandoned"])),
            report=draw(st.sampled_from([None, {}, "junk", factories.graded_report(70)])),
            opened=draw(st.booleans()),
            completed=draw(st.booleans()),
            current_problem_id=draw(st.sampled_from([None, 1, 2])),
        )
        for attempt_id in range(1, count + 1)
    ]


@given(rows=_histories())
def test_a_stage_is_finished_or_started_never_both_and_only_graded_stages_have_grades(
    rows: list[HistoryRow],
) -> None:
    history = fold_history(rows)

    assert set(history.problems) == {row.problem_id for row in rows}
    for problem_id, problem in history.problems.items():
        assert not problem.finished & problem.started
        assert problem.finished | problem.started == {
            row.stage or 4 for row in rows if row.problem_id == problem_id
        }
        assert set(problem.grades) <= problem.finished & {4, 5}


@given(rows=_histories())
def test_each_listed_session_is_the_latest_finished_one_that_shows_its_level(
    rows: list[HistoryRow],
) -> None:
    history = fold_history(rows)

    for problem_id, problem in history.problems.items():
        assert set(problem.sessions) <= problem.finished - {4}
        for level, session_id in problem.sessions.items():
            # A one-row fold says whether that row finished its level.
            showing = [
                row.session_id
                for row in rows
                if (row.problem_id, row.current_problem_id, row.stage)
                == (problem_id, problem_id, level)
                and fold_history([row]).problems[problem_id].finished
            ]
            assert session_id == showing[-1]


@pytest.fixture
async def db() -> AsyncIterator[AsyncSession]:
    engine = await factories.create_sqlite_stage_db()
    async with AsyncSession(engine, expire_on_commit=False) as session:
        yield session
    await engine.dispose()


async def test_history_is_one_statement(db: AsyncSession) -> None:
    concept = await factories.make_concept(db, TEST_SPACE_ID)
    walked = await factories.make_problem(db, concept, "p01")
    unopened = await factories.make_problem(db, concept, "p02", difficulty="hard")
    someone_else = await factories.make_problem(db, concept, "p03")

    async def _attempt(
        problem: Any, stage: int, *, user_id: str = TEST_USER_ID, status: str = "ended", **row: Any
    ) -> int:
        session = await factories.make_session(
            db, user_id=user_id, course_id=TEST_SPACE_ID, status=status
        )
        attempt = await factories.make_attempt(db, session, problem)
        await factories.make_stage_row(db, attempt, stage, **row)
        return int(session.id)

    await _attempt(walked, 1, completed=True)
    live_id = await _attempt(unopened, 2, status="active")
    await _attempt(someone_else, 1, user_id=TEST_USER_ID_2, opened=True)
    await db.commit()
    statements: list[str] = []
    event.listen(
        db.get_bind(),
        "before_cursor_execute",
        lambda conn, cursor, statement, *rest: statements.append(statement),
    )

    history = await load_stage_history(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)

    assert len(statements) == 1
    assert set(history.problems) == {walked.id, unopened.id}
    assert history.problems[int(walked.id)].finished == {1}
    assert history.resumable == ResumableSession(live_id, 2, "p02", int(concept.id), "hard")

    statements.clear()
    practised = await practised_problem_ids(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID)

    assert practised == {walked.id}
    assert len(statements) == 1
    assert "problem_attempts" not in statements[0]
