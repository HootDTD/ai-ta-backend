"""Guided and Coached turns through the two routes and the database (contracts 6.4, 6.5)."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import Result, select
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import StructuredLLMError
from apollo.conftest import TEST_SPACE_ID, TEST_USER_ID
from apollo.persistence.models import StudentProgress, TutoringMessage
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.errors import TutorUnavailableError
from apollo.stages.guards import StageContext, load_stage_context
from apollo.stages.practice import citations, turn, tutor
from apollo.stages.practice.citations import SourceBundle
from apollo.stages.practice.state import StepSources
from apollo.stages.practice.tests import _builders, _env, _seed
from apollo.stages.practice.tests._stages import StageModel
from apollo.stages.script_schema import StoredScript

_Env = _env.Env
_OUTAGE = StructuredLLMError("transport")
_PLAN = "continuity gives the speed, then an energy balance gives the pressure"


@pytest.fixture
def model(monkeypatch: pytest.MonkeyPatch) -> StageModel:
    fake = StageModel()
    monkeypatch.setattr(tutor, "call_structured", fake)
    return fake


def _stated(check: int, number: str, unit: str) -> dict[str, Any]:
    quote = f"{number} {unit}"
    return {"check": check, "number": number, "unit": unit, "quote": quote, "verdict": "same"}


def _judged(**found: Any) -> dict[str, Any]:
    return {"kind": "answer", **found}


def _plan_judged() -> dict[str, Any]:
    return _judged(plan_verdict="reaches", plan_quote=_PLAN)


class _Attempt:
    """One attempt played through a route, carrying ``rev`` from turn to turn."""

    def __init__(self, env: _Env, *, stage: int, written: StoredScript | None = None) -> None:
        self.env = env
        self.seeded = env.seed(stage=stage, written=written)
        self.rev = 0

    def turn(self, action: str, message: str | None = None, *, status: int = 200) -> Any:
        response = self.env.turn(self.seeded.session_id, action, self.rev, message)
        assert response.status_code == status, response.text
        if status == 200:
            self.rev = response.json()["practice"]["rev"]
        return response.json()

    def answer(self, message: str) -> Any:
        return self.turn("answer", message)

    def row(self) -> Any:
        async def _read(db: AsyncSession) -> Any:
            found: Result[Any] = await db.execute(
                select(StageAttempt.stage, StageAttempt.practice_state)
            )
            return found.one()

        return self.env.run(_read)

    def reply_steps(self) -> list[tuple[str, int | None]]:
        async def _read(db: AsyncSession) -> list[tuple[str, int | None]]:
            found: Any = await db.scalars(
                select(TutoringMessage.message_metadata)
                .where(TutoringMessage.role == "apollo")
                .order_by(TutoringMessage.turn_index)
            )
            return [(m["tutor"]["action"], m["tutor"]["step"]) for m in found]

        return self.env.run(_read)

    def xp(self) -> int | None:
        return self.env.run(lambda db: db.scalar(select(StudentProgress.xp_total)))


def _statuses(body: Any) -> list[str]:
    return [step["status"] for step in body["practice"]["steps"]]


def test_full_guided_problem_with_hint_reason_and_shown_step(env: _Env, model: StageModel) -> None:
    """Contracts 6.5 Guided: every step listed, a hint costs "own", a right number
    owes its reason, and two misses show the step."""
    attempt = _Attempt(env, stage=2, written=_builders.fluid())
    opened = attempt.turn("open")
    assert (opened["practice"]["stage"], _statuses(opened)) == (2, ["current", "todo", "todo"])
    assert opened["practice"]["next_hint"] == "nudge"
    before = model.purposes().count("tutor_judge")

    hinted = attempt.turn("hint")

    assert (hinted["practice"]["hints"]["used"], hinted["practice"]["next_hint"]) == (1, "formula")
    assert model.purposes().count("tutor_judge") == before
    assert [role for role, _ in env.messages(attempt.seeded.session_id)] == ["apollo", "apollo"]

    asked = attempt.answer("4 m/s")
    assert _statuses(asked)[0] == "current"

    model.judged.append(_judged(gave_reason=True, reason_quote="same flow in a narrower pipe"))
    closed = attempt.answer("same flow in a narrower pipe")
    assert _statuses(closed) == ["hint", "current", "todo"]

    model.judged += [{"kind": "give_up"}, {"kind": "give_up"}]
    attempt.answer("no idea")
    shown = attempt.answer("still no idea")
    assert _statuses(shown) == ["hint", "shown", "current"]

    model.judged.append(
        _judged(
            stated=[_stated(0, "194000", "Pa")], gave_reason=True, reason_quote="energy balance"
        )
    )
    done = attempt.answer("194000 Pa from the energy balance")

    assert done["practice"]["finished"]
    assert [step["outcome"] for step in done["recap"]["steps"]] == ["hint", "shown", "own"]
    assert (done["recap"]["stage"], done["recap"]["xp_earned"], attempt.xp()) == (2, 20, 20)


def test_full_coached_problem_in_the_students_own_order(env: _Env, model: StageModel) -> None:
    """Contracts 6.5 Coached: a plan first, then steps in any order, listed as done."""
    attempt = _Attempt(env, stage=3, written=_builders.fluid())
    opened = attempt.turn("open")
    assert (opened["practice"]["awaiting"], opened["practice"]["steps"]) == ("plan", [])
    assert model.calls == []  # the opening is worded by code

    model.judged.append(_plan_judged())
    planned = attempt.answer(_PLAN)
    assert planned["practice"]["awaiting"] == "answer"

    words = "faster water means lower pressure"
    model.judged.append(
        _judged(
            matched_step=1,
            idea=[{"check": 1, "verdict": "right", "missing_part": None, "evidence_quote": words}],
        )
    )
    first = attempt.answer(words)
    assert [step["name"] for step in first["practice"]["steps"]] == ["Terms that drop out"]

    model.judged.append(
        _judged(
            matched_step=0,
            stated=[_stated(0, "4", "m/s")],
            reasons=[{"step": 0, "quote": "the flow is conserved"}],
        )
    )
    attempt.answer("4 m/s because the flow is conserved")
    model.judged.append(
        _judged(
            matched_step=2,
            stated=[_stated(0, "194000", "Pa")],
            reasons=[{"step": 2, "quote": "energy balance"}],
        )
    )
    done = attempt.answer("194000 Pa from the energy balance")

    assert done["practice"]["finished"]
    assert [step["name"] for step in done["practice"]["steps"]] == [
        "Terms that drop out",
        "Speed at the narrow section",
        "Pressure at the narrow section",
    ]
    assert (done["recap"]["xp_earned"], attempt.xp()) == (30, 30)


def test_coached_own_route_completes_on_the_final_answer(env: _Env, model: StageModel) -> None:
    """Contracts 6.5: a reasoned final answer closes what the student did their own way."""
    attempt = _Attempt(env, stage=3, written=_builders.fluid())
    attempt.turn("open")
    model.judged.append(
        _judged(
            matched_step=2,
            stated=[_stated(2, "194000", "Pa")],
            reasons=[{"step": 2, "quote": "energy balance"}],
        )
    )

    done = attempt.answer("P2 = 194000 Pa by an energy balance")

    assert done["practice"]["finished"]
    assert [step["name"] for step in done["recap"]["steps"]] == [
        "Your own route",
        "Pressure at the narrow section",
    ]


def test_failed_hint_spends_nothing_and_failed_more_help_keeps_the_stage(
    env: _Env, model: StageModel
) -> None:
    """Contracts 6.4 D: the state is stored only with the reply."""
    attempt = _Attempt(env, stage=2)
    attempt.turn("open")
    before = attempt.row()

    for action in ("hint", "more_help"):
        model.replies.append(_OUTAGE)
        refused = attempt.turn(action, status=503)
        assert refused["error_code"] == "tutor_unavailable"
        attempt.rev += 2  # the claim and its release each moved it
        assert attempt.row() == before

    assert len(env.messages(attempt.seeded.session_id)) == 1
    hinted = attempt.turn("hint")
    assert (hinted["practice"]["stage"], hinted["practice"]["hints"]["used"]) == (2, 1)


def test_drop_down_through_the_route_then_finish_pays_the_lowest_stage(
    env: _Env, model: StageModel
) -> None:
    """Rule 21: XP and the record are the lowest stage used."""
    attempt = _Attempt(env, stage=3)
    attempt.turn("open")

    assert attempt.turn("more_help")["practice"]["stage"] == 2
    assert attempt.turn("more_help")["practice"]["stage"] == 1
    attempt.answer(_seed.ANSWERS[0])
    done = attempt.answer(_seed.ANSWERS[1])

    recap = done["recap"]
    assert (recap["stage"], recap["started_stage"], recap["xp_earned"]) == (1, 3, 10)
    assert (attempt.row().stage, attempt.xp()) == (1, 10)


def test_guided_to_walkthrough_drop_teaches_the_current_step(env: _Env, model: StageModel) -> None:
    """Spec "I need more help": the step in play is now taught outright."""
    attempt = _Attempt(env, stage=2)
    attempt.turn("open")

    dropped = attempt.turn("more_help")

    assert not dropped["practice"]["finished"] and "recap" not in dropped
    assert (dropped["practice"]["stage"], _statuses(dropped)) == (1, ["current"])
    assert not dropped["practice"]["can_drop_down"]
    sent = model.calls[-1]["payload"]
    assert (model.calls[-1]["purpose"], sent["stage"]) == ("tutor_writer", "walkthrough")
    assert sent["step"]["formula"]["name"] == _seed.script().steps[0].formula.name
    assert sent["step"]["instruction"] == _seed.script().steps[0].instruction


def test_more_help_that_finishes_the_problem_returns_a_recap(env: _Env, model: StageModel) -> None:
    """Walkthrough owes no reason, so a drop can close the last step."""
    attempt = _Attempt(env, stage=2)
    attempt.turn("open")
    model.judged.append(
        _judged(
            stated=[_stated(0, "4", "m/s")], gave_reason=True, reason_quote="the flow is conserved"
        )
    )
    attempt.answer("4 m/s because the flow is conserved")
    owing = attempt.answer("194000 Pa")
    assert not owing["practice"]["finished"]

    done = attempt.turn("more_help")

    assert done["practice"]["finished"]
    assert (done["recap"]["stage"], done["recap"]["xp_earned"]) == (1, 10)
    assert done["recap"]["progress"]["xp_earned"] == 10


def test_sources_after_a_drop_follow_the_new_stage(
    env: _Env, model: StageModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contracts 6.8: snippets are filtered for the stage now in force, not the
    one the guard read. Coached looks a step up only when a hint names it."""
    seen: list[tuple[str, int, int]] = []

    def spy(name: str, result: Any) -> None:
        async def _run(
            db: AsyncSession, *, context: StageContext, step_index: int, **_: Any
        ) -> Any:
            seen.append((name, context.stage, step_index))
            return result

        monkeypatch.setattr(citations, f"{name}_step_sources", _run)

    spy("find", StepSources())
    spy("reload", SourceBundle())
    attempt = _Attempt(env, stage=3)
    attempt.turn("open")
    model.judged.append(_plan_judged())
    attempt.answer(_PLAN)
    assert seen == []

    attempt.turn("hint")
    assert seen == [("find", 3, 0), ("reload", 3, 0)]
    seen.clear()

    attempt.turn("more_help")
    assert seen == [("reload", 2, 0)]
    seen.clear()

    attempt.turn("more_help")
    assert seen == [("reload", 1, 0)]


def test_a_coached_step_is_looked_up_for_its_hint_and_reread_when_matched(
    env: _Env, model: StageModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contracts 6.8: no step is in play in Coached, so a later turn re-reads only
    what the matched step already has."""
    lookups = AsyncMock(return_value=StepSources(chunk_ids=[7], markers=["[Notes, p. 1]"]))
    rereads = AsyncMock(return_value=SourceBundle())
    monkeypatch.setattr(citations, "find_step_sources", lookups)
    monkeypatch.setattr(citations, "reload_step_sources", rereads)
    attempt = _Attempt(env, stage=3)
    attempt.turn("open")
    attempt.turn("hint")
    model.judged.append(
        _judged(
            matched_step=0,
            plan_verdict="reaches",
            plan_quote=_PLAN,
            stated=[_stated(0, "4", "m/s")],
        )
    )
    attempt.answer(f"{_PLAN}: 4 m/s")

    assert lookups.await_count == 1
    assert [call.kwargs["step_index"] for call in rereads.await_args_list] == [0, 0]


@pytest.mark.parametrize("stage", [2, 3])
@pytest.mark.parametrize("failing", ["judged", "replies"])
def test_student_row_survives_model_failure_at_stages_two_and_three(
    env: _Env, model: StageModel, stage: int, failing: str
) -> None:
    """Rule 22: a sent message is kept, and ``retry`` re-runs it."""
    attempt = _Attempt(env, stage=stage)
    attempt.turn("open")
    getattr(model, failing).append(_OUTAGE)

    refused = attempt.turn("answer", "3 m/s", status=503)

    assert refused["error_code"] == "tutor_unavailable"
    assert env.messages(attempt.seeded.session_id)[-1] == ("student", "3 m/s")
    attempt.rev += 2
    retried = attempt.turn("retry")
    assert retried["practice"]["pending"] is None
    assert [role for role, _ in env.messages(attempt.seeded.session_id)] == [
        "apollo",
        "student",
        "apollo",
    ]


@pytest.mark.parametrize("stage", [2, 3])
async def test_no_transaction_is_open_at_any_model_call_at_stages_two_and_three(
    turn_db: AsyncSession, model: StageModel, no_sources: None, stage: int
) -> None:
    """Contracts 6.4 B, for the judge, the writer and the draft check."""
    seen: list[tuple[str, bool]] = []
    model.on_call = lambda: seen.append((model.calls[-1]["purpose"], turn_db.in_transaction()))
    seeded = await _seed.seed_scripted(
        turn_db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, stage=stage
    )
    rev = 0
    for action, message in (("open", None), ("hint", None), ("answer", "3 m/s")):
        context = await load_stage_context(turn_db, session_id=seeded.session_id)
        body = await turn.run_turn(
            turn_db,
            context=context,
            action=action,  # type: ignore[arg-type]
            message=message,
            rev=rev,
            emit=lambda event, data: None,
        )
        rev = body["practice"]["rev"]

    assert {purpose for purpose, _ in seen} == {"tutor_judge", "tutor_writer", "leak_judge"}
    assert not any(open_ for _, open_ in seen)


def test_coached_response_and_snapshot_name_no_undone_step(env: _Env, model: StageModel) -> None:
    """Rule 6: the browser is sent no undone step, neither its name nor its number."""
    attempt = _Attempt(env, stage=3, written=_builders.fluid())
    opened = attempt.turn("open")
    model.judged.append(_plan_judged())
    planned = attempt.answer(_PLAN)
    model.judged.append(_judged(matched_step=1))
    matched = attempt.answer("something about the terms")
    names = [step.name for step in _builders.fluid().steps]

    for body in (opened, planned, matched):
        assert body["practice"]["steps"] == []
        assert not any(name in str(body) for name in names)
    assert attempt.reply_steps() == [("open", None), ("answer", None), ("answer", None)]

    hinted = attempt.turn("hint")
    assert hinted["practice"]["steps"] == []
    assert attempt.reply_steps()[-1] == ("hint", 1)

    snapshot = env.client.get(f"/apollo/sessions/{attempt.seeded.session_id}", headers=_env.HEADERS)
    assert snapshot.status_code == 200, snapshot.text
    assert snapshot.json()["practice"]["steps"] == []
    assert not any(name in str(snapshot.json()["practice"]) for name in names)


def test_coached_history_is_the_last_eight_rows_and_typed_text_is_kept_whole(
    env: _Env, model: StageModel, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Contracts 6.7: the calls see eight rows; what the student typed anywhere in
    the attempt stays theirs to say."""
    sent: list[tutor.TurnContext] = []
    write = tutor.write_reply

    async def write_reply(transition: Any, context: tutor.TurnContext, **kwargs: Any) -> Any:
        sent.append(context)
        return await write(transition, context, **kwargs)

    monkeypatch.setattr(tutor, "write_reply", write_reply)
    attempt = _Attempt(env, stage=3)
    attempt.turn("open")
    for number in range(6):
        model.judged.append({"kind": "question"})
        attempt.answer(f"question {number}?")

    assert model.calls[-3]["purpose"] == "tutor_judge"
    assert len(model.calls[-3]["payload"]["history"]) == 8
    assert sent[-1].attempt_text.split("\n") == [f"question {number}?" for number in range(6)]

    attempt.turn("more_help")
    assert len(sent[-1].history) == 8


def test_clean_walkthrough_recommends_guided(env: _Env, model: StageModel) -> None:
    """Contracts 5.4: with stage 2 served, a clean Walkthrough leads to it."""
    attempt = _Attempt(env, stage=1)
    attempt.turn("open")
    attempt.answer(_seed.ANSWERS[0])

    done = attempt.answer(_seed.ANSWERS[1])

    assert done["recap"]["next"]["stage"] == 2


async def test_a_retry_with_the_model_still_down_keeps_the_row(
    turn_db: AsyncSession, model: StageModel, no_sources: None
) -> None:
    """Rule 22 at stage 3: ``retry`` stores no second row."""
    seeded = await _seed.seed_scripted(
        turn_db, user_id=TEST_USER_ID, course_id=TEST_SPACE_ID, stage=3
    )

    async def run(action: str, rev: int, message: str | None = None) -> Any:
        context = await load_stage_context(turn_db, session_id=seeded.session_id)
        return await turn.run_turn(
            turn_db,
            context=context,
            action=action,  # type: ignore[arg-type]
            message=message,
            rev=rev,
            emit=lambda event, data: None,
        )

    rev = (await run("open", 0))["practice"]["rev"]
    model.judged += [_OUTAGE, _OUTAGE]
    for action, sent in (("answer", rev), ("retry", rev + 2)):
        with pytest.raises(TutorUnavailableError):
            await run(action, sent, "3 m/s")

    rows: Any = await turn_db.scalars(
        select(TutoringMessage.role).order_by(TutoringMessage.turn_index)
    )
    assert list(rows) == ["apollo", "student"]
