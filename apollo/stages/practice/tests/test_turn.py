"""One practice turn from accept to reply (contracts 6.4, 6.6, 6.7)."""

from __future__ import annotations

import asyncio
import logging
from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Result, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import StructuredLLMError
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import Problem, StudentProgress, TutoringMessage
from apollo.persistence.stage_models import ProblemStepScript, StageAttempt
from apollo.stages import topup_hook
from apollo.stages.errors import (
    StepScriptChangedError,
    StepScriptUnavailableError,
    TutorUnavailableError,
)
from apollo.stages.guards import load_stage_context
from apollo.stages.practice import finish, turn, turn_store
from apollo.stages.practice.engine import Action
from apollo.stages.practice.tests import _builders, _seed
from apollo.stages.practice.tests._model import TurnModel, written
from apollo.stages.script_schema import script_sha
from apollo.stages.scripts import solution_fingerprint

pytestmark = pytest.mark.usefixtures("no_sources")

_OUTAGE = StructuredLLMError("transport")


async def _seeded(db: AsyncSession, **kwargs: Any) -> _seed.Seeded:
    return await _seed.seed_scripted(db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, **kwargs)


async def _run(
    db: AsyncSession,
    seeded: _seed.Seeded,
    action: Action,
    rev: int,
    message: str | None = None,
    events: list[str] | None = None,
) -> dict[str, Any]:
    context = await load_stage_context(db, session_id=seeded.session_id)

    def emit(event: str, data: dict[str, Any]) -> None:
        if events is not None:
            events.append(data["stage"] if event == "working" else event)

    return await turn.run_turn(
        db, context=context, action=action, message=message, rev=rev, emit=emit
    )


async def _rows(db: AsyncSession) -> list[tuple[str, str]]:
    result: Result[Any] = await db.execute(
        select(TutoringMessage.role, TutoringMessage.content).order_by(TutoringMessage.turn_index)
    )
    return [(str(r.role), str(r.content)) for r in result]


async def _stage_row(db: AsyncSession) -> Any:
    result: Result[Any] = await db.execute(
        select(
            StageAttempt.practice_rev,
            StageAttempt.turn_claimed_at,
            StageAttempt.opened_at,
            StageAttempt.practice_state,
        )
    )
    return result.one()


async def test_no_transaction_is_open_at_any_model_call(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.4 B: no transaction and no row lock is held across a model call."""
    seen: list[tuple[str, bool]] = []
    model.on_call = lambda: seen.append((model.calls[-1]["purpose"], turn_db.in_transaction()))
    seeded = await _seeded(turn_db)

    opened = await _run(turn_db, seeded, "open", 0)
    missed = await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "3 m/s")
    await _run(turn_db, seeded, "answer", missed["practice"]["rev"], "4 m/s")

    assert seen == [
        ("tutor_writer", False),
        ("tutor_judge", False),
        ("tutor_writer", False),
        ("tutor_writer", False),
    ]


@pytest.mark.parametrize("failing", ["judged", "replies"])
async def test_student_row_survives_model_failure(
    turn_db: AsyncSession, model: TurnModel, failing: str
) -> None:
    """Rule 22: a sent message is kept, and the turn can be retried."""
    seeded = await _seeded(turn_db)
    opened = await _run(turn_db, seeded, "open", 0)
    getattr(model, failing).append(_OUTAGE)

    with pytest.raises(TutorUnavailableError) as refused:
        await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "3 m/s")

    assert (await _rows(turn_db))[-1] == ("student", "3 m/s")
    view = await turn_store.current_view(turn_db, seeded.attempt_id)
    # Contracts 6.4: the body is {id, turn_index}, with no message text.
    assert refused.value.student_message == {"id": view["pending"]["message_id"], "turn_index": 1}
    row = await _stage_row(turn_db)
    assert row.turn_claimed_at is None
    assert view["pending"]["action"] == "answer"
    assert not view["in_flight"]


async def test_a_cancelled_turn_gives_its_claim_back(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.4 D: release runs on cancellation too."""
    seeded = await _seeded(turn_db)
    model.replies.append(asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await _run(turn_db, seeded, "open", 0)

    row = await _stage_row(turn_db)
    assert (row.turn_claimed_at, row.practice_rev) == (None, 2)


async def test_failed_open_writes_nothing(turn_db: AsyncSession, model: TurnModel) -> None:
    """Contracts 6.4: a failed ``open`` stores no row and no state."""
    seeded = await _seeded(turn_db)
    model.replies.append(_OUTAGE)

    with pytest.raises(TutorUnavailableError) as refused:
        await _run(turn_db, seeded, "open", 0)

    assert refused.value.student_message is None
    assert await _rows(turn_db) == []
    row = await _stage_row(turn_db)
    assert (row.turn_claimed_at, row.opened_at, row.practice_state) == (None, None, {})


async def test_open_twice_returns_the_stored_opening_without_a_model_call(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.4: ``open`` runs once."""
    seeded = await _seeded(turn_db)
    model.replies.append(written("Here is the first step."))
    first = await _run(turn_db, seeded, "open", 0)
    events: list[str] = []

    again = await _run(turn_db, seeded, "open", 0, events=events)

    assert again == first
    assert again["reply"]["content"] == "Here is the first step."
    assert events == ["received", "reply", "complete"]
    assert model.purposes() == ["tutor_writer"]
    assert len(await _rows(turn_db)) == 1


async def test_retry_reuses_the_pending_row(turn_db: AsyncSession, model: TurnModel) -> None:
    """Rule 22: ``retry`` re-runs the stored message and stores it no second time."""
    seeded = await _seeded(turn_db)
    opened = await _run(turn_db, seeded, "open", 0)
    model.replies.append(_OUTAGE)
    with pytest.raises(TutorUnavailableError):
        await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "4 m/s")
    rev = (await turn_store.current_view(turn_db, seeded.attempt_id))["rev"]

    retried = await _run(turn_db, seeded, "retry", rev, "something else")

    assert [role for role, _ in await _rows(turn_db)] == ["apollo", "student", "apollo"]
    assert retried["practice"]["steps"][0]["status"] == "own"
    assert retried["practice"]["pending"] is None
    assert model.calls[-1]["payload"]["student_message"] == "4 m/s"


async def test_the_writer_is_sent_the_history_of_the_step_in_play(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.7: history is the current step's turns; closed steps are one line."""
    seeded = await _seeded(turn_db)
    model.replies += [written("Start."), written("Look again."), written("Next one.")]
    opened = await _run(turn_db, seeded, "open", 0)
    missed = await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "3 m/s")
    closed = await _run(turn_db, seeded, "answer", missed["practice"]["rev"], "4 m/s")

    await _run(turn_db, seeded, "answer", closed["practice"]["rev"], "1000 Pa")

    assert model.calls[-2]["payload"]["history"] == [{"role": "hoot", "text": "Next one."}]
    assert model.calls[-3]["payload"]["history"] == [
        {"role": "hoot", "text": "Start."},
        {"role": "student", "text": "3 m/s"},
        {"role": "hoot", "text": "Look again."},
    ]


async def test_the_reply_row_names_the_step_it_teaches(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.4 rows: ``tutor`` carries the 1-based step and the action."""
    seeded = await _seeded(turn_db)
    opened = await _run(turn_db, seeded, "open", 0)
    await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "4 m/s")

    stored: Any = await turn_db.scalars(
        select(TutoringMessage.message_metadata)
        .where(TutoringMessage.role == "apollo")
        .order_by(TutoringMessage.turn_index)
    )
    assert [(m["tutor"]["step"], m["tutor"]["action"]) for m in stored] == [
        (1, "open"),
        (2, "answer"),
    ]


async def _finishing_turn(db: AsyncSession, events: list[str] | None = None) -> dict[str, Any]:
    seeded = await _seeded(db)
    opened = await _run(db, seeded, "open", 0)
    first = await _run(db, seeded, "answer", opened["practice"]["rev"], _seed.ANSWERS[0])
    rev = first["practice"]["rev"]
    return await _run(db, seeded, "answer", rev, _seed.ANSWERS[1], events=events)


@pytest.mark.parametrize("broken", ["topup", "recap"])
async def test_topup_failure_after_commit_still_returns_the_recap(
    turn_db: AsyncSession, model: TurnModel, monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    """Contracts 6.6: nothing after the commit turns a paid completion into an error."""
    monkeypatch.setenv("APOLLO_STAGES_COURSE_IDS", str(TEST_SPACE_ID))
    topup = AsyncMock(return_value=False)
    monkeypatch.setattr(topup_hook, "request_topup", topup)
    if broken == "topup":
        topup.side_effect = RuntimeError("queue down")
    else:
        monkeypatch.setattr(finish, "serve_recap", AsyncMock(side_effect=RuntimeError("no pool")))

    done = await _finishing_turn(turn_db)

    assert done["practice"]["finished"]
    assert done["recap"]["xp_earned"] == 10
    assert done["recap"]["progress"]["xp_earned"] == 10
    assert done["recap"]["next"]["ready"] is not None
    assert await turn_db.scalar(select(StudentProgress.xp_total)) == 10
    topup.assert_awaited_once()


async def test_the_reply_is_emitted_only_after_the_commit(
    turn_db: AsyncSession, model: TurnModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contracts 6.4 C: nothing of Hoot's reply is sent before it is stored."""
    seeded = await _seeded(turn_db)
    events: list[str] = []
    opened = await _run(turn_db, seeded, "open", 0, events=events)
    assert events == ["received", "sources", "writing", "verifying", "reply", "complete"]
    real = turn_store.finish_turn

    async def finish_turn(*args: Any, **kwargs: Any) -> turn_store.FinishedTurn:
        stored = await real(*args, **kwargs)
        events.append("committed")
        return stored

    monkeypatch.setattr(turn_store, "finish_turn", finish_turn)
    events.clear()

    await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "4 m/s", events=events)

    assert events == [
        "received",
        "checking",
        "sources",
        "writing",
        "verifying",
        "committed",
        "reply",
        "complete",
    ]


def _as_written(problem: Problem) -> dict[str, Any]:
    stored = _seed.script()
    return {
        "status": "usable",
        "script": stored.model_dump(mode="json"),
        "script_sha": script_sha(stored),
        "solution_fingerprint": solution_fingerprint(problem),
    }


async def _set_script(db: AsyncSession, values: dict[str, Any]) -> None:
    await db.execute(update(ProblemStepScript).values(**values))
    await db.commit()


@pytest.mark.parametrize(
    "broken",
    [{"status": "unusable"}, {"solution_fingerprint": "older"}, {"script": {}}],
)
async def test_script_changed_and_script_missing_codes(
    turn_db: AsyncSession, model: TurnModel, broken: dict[str, Any]
) -> None:
    """Contracts 6.4: with no usable script a turn is unavailable, opened or not;
    a rewritten script under an opened attempt is changed."""
    seeded = await _seeded(turn_db)
    usable = _as_written(await turn_db.get_one(Problem, seeded.problem_id))
    await _set_script(turn_db, broken)
    with pytest.raises(StepScriptUnavailableError):
        await _run(turn_db, seeded, "open", 0)

    await _set_script(turn_db, usable)
    opened = await _run(turn_db, seeded, "open", 0)
    for values, error in (
        (broken, StepScriptUnavailableError),
        ({**usable, "script_sha": "rewritten"}, StepScriptChangedError),
    ):
        await _set_script(turn_db, values)
        with pytest.raises(error):
            await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "4 m/s")

    assert [role for role, _ in await _rows(turn_db)] == ["apollo"]
    assert model.purposes() == ["tutor_writer"]


async def test_full_walkthrough_closes_own_shown_and_early_steps(
    turn_db: AsyncSession, model: TurnModel
) -> None:
    """Contracts 6.5: two misses show a step, a met step closes ``own``, and a
    value given early closes its step without a turn of its own."""
    seeded = await _seeded(turn_db, written=_builders.fluid())
    reply = await _run(turn_db, seeded, "open", 0)
    for message, judged in (
        ("3 m/s", None),
        ("2 m/s", None),
        (
            "continuity gives the same flow, so faster means lower pressure; P2 = 194000 Pa",
            {
                "kind": "answer",
                "idea": [
                    {
                        "check": 0,
                        "verdict": "right",
                        "missing_part": None,
                        "evidence_quote": "faster means lower pressure",
                    }
                ],
            },
        ),
    ):
        if judged:
            model.judged.append(judged)
        reply = await _run(turn_db, seeded, "answer", reply["practice"]["rev"], message)

    assert [step["status"] for step in reply["practice"]["steps"]] == ["shown", "own", "own"]
    assert reply["practice"]["finished"]
    assert [step["outcome"] for step in reply["recap"]["steps"]] == ["shown", "own", "own"]


async def test_each_numeric_answer_logs_its_cell_and_no_text(
    turn_db: AsyncSession, model: TurnModel, caplog: pytest.LogCaptureFixture
) -> None:
    """One line per numeric check, for the pilot: never the text or the saved value."""
    seeded = await _seeded(turn_db, written=_builders.fluid_numeric())
    opened = await _run(turn_db, seeded, "open", 0)
    caplog.set_level(logging.INFO, logger="apollo.stages.practice.turn")

    await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "my secret is 7 m/s")

    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("apollo_practice_numeric")
    ]
    assert len(lines) == 1
    assert lines[0].startswith("apollo_practice_numeric message_id=")
    assert lines[0].endswith("check=0 code=wrong judge=different cell=charge")
    assert "secret" not in lines[0]


async def test_the_log_claims_no_judge_verdict_when_no_judge_ran(
    turn_db: AsyncSession, model: TurnModel, caplog: pytest.LogCaptureFixture
) -> None:
    """The pilot measures the judge from this line, so a number code accepted alone
    must not read as the judge agreeing with it."""
    seeded = await _seeded(turn_db, written=_builders.fluid_numeric())
    opened = await _run(turn_db, seeded, "open", 0)
    caplog.set_level(logging.INFO, logger="apollo.stages.practice.turn")

    await _run(turn_db, seeded, "answer", opened["practice"]["rev"], "4 m/s")
    lines = [
        record.getMessage()
        for record in caplog.records
        if record.getMessage().startswith("apollo_practice_numeric")
    ]

    assert not [call for call in model.calls if call["purpose"] == "tutor_judge"]
    assert lines[0].endswith("code=correct judge=None cell=accept")
