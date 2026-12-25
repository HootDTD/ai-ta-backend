"""The JSON practice route: guards, message rules, refusals and the model reading
the answer (contracts 6.4)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.agent.structured_llm import StructuredLLMError
from apollo.persistence.models import Problem, TutoringSession
from apollo.persistence.stage_models import ProblemStepScript, StageAttempt
from apollo.stages import practice
from apollo.stages.practice.state import TURN_LIMIT, dump_state, load_state
from apollo.stages.practice.tests import _builders, _env, _seed
from apollo.stages.practice.tests._model import TurnModel, written
from apollo.stages.script_schema import StoredScript

_Env = _env.Env


def _opened(env: _Env, **kwargs: Any) -> tuple[_seed.Seeded, int]:
    seeded = env.seed(**kwargs)
    response = env.turn(seeded.session_id, "open", 0)
    assert response.status_code == 200, response.text
    return seeded, response.json()["practice"]["rev"]


def _set(env: _Env, table: Any, **values: Any) -> None:
    async def _update(db: AsyncSession) -> None:
        await db.execute(update(table).values(**values))

    env.run(_update)


def _refused(env: _Env, seeded: _seed.Seeded, code: str, status: int = 409, **turn: Any) -> Any:
    before = env.messages(seeded.session_id)
    response = env.turn(seeded.session_id, **turn)
    assert (response.status_code, response.json()["error_code"]) == (status, code)
    assert response.json()["message"]
    assert env.messages(seeded.session_id) == before
    return response.json()


def test_a_turn_answers_in_the_contract_shape(env: _Env) -> None:
    seeded = env.seed()

    body = env.turn(seeded.session_id, "open", 0).json()

    assert set(body) == {"reply", "practice"}
    assert body["reply"] == {"id": body["reply"]["id"], "content": "Keep going.", "citations": []}
    assert (body["practice"]["rev"], body["practice"]["opened"]) == (2, True)


@pytest.mark.parametrize(
    ("turn", "code", "carries_view"),
    [
        ({"action": "hint", "rev": 2}, "action_not_allowed", True),
        ({"action": "more_help", "rev": 2}, "action_not_allowed", True),
        ({"action": "retry", "rev": 2}, "practice_turn_conflict", True),
        ({"action": "answer", "rev": 0, "message": "4 m/s"}, "practice_turn_conflict", True),
    ],
)
def test_each_action_error_has_its_code_and_body(
    env: _Env, turn: dict[str, Any], code: str, carries_view: bool
) -> None:
    seeded, _ = _opened(env)

    body = _refused(env, seeded, code, **turn)

    assert ("practice" in body) is carries_view
    assert body["practice"]["rev"] == 2


def test_an_answer_before_open_is_not_allowed(env: _Env) -> None:
    body = _refused(env, env.seed(), "action_not_allowed", action="answer", rev=0, message="4 m/s")

    assert body["practice"]["opened"] is False


def test_a_finished_problem_answers_with_its_recap(env: _Env) -> None:
    seeded, rev = _opened(env)
    for message in _seed.ANSWERS:
        done = env.turn(seeded.session_id, "answer", rev, message).json()
        rev = done["practice"]["rev"]

    body = _refused(env, seeded, "practice_finished", action="answer", rev=rev, message="4 m/s")

    assert body["practice"]["finished"] is True
    assert body["recap"]["steps"] == done["recap"]["steps"]


def test_a_held_claim_answers_in_progress(env: _Env) -> None:
    seeded, rev = _opened(env)
    _set(env, StageAttempt, turn_claimed_at=datetime.now(UTC))

    _refused(env, seeded, "practice_turn_in_progress", action="answer", rev=rev, message="4 m/s")


def test_the_turn_limit_has_its_code(env: _Env) -> None:
    seeded, rev = _opened(env)

    async def _spend(db: AsyncSession) -> None:
        row = await db.get_one(StageAttempt, seeded.attempt_id)
        state = load_state(row.practice_state)  # type: ignore[arg-type]  # untyped column
        assert state is not None
        row.practice_state = dump_state(state.model_copy(update={"turns": TURN_LIMIT}))  # type: ignore[assignment]

    env.run(_spend)

    body = _refused(env, seeded, "turn_limit_reached", action="answer", rev=rev, message="4 m/s")
    assert body["practice"]["rev"] == rev


@pytest.mark.parametrize(
    ("table", "values", "code"),
    [
        (TutoringSession, {"status": "ended"}, "session_closed"),
        (Problem, {"quarantined_at": datetime.now(UTC)}, "problem_withdrawn"),
        (ProblemStepScript, {"script_sha": "rewritten"}, "step_script_changed"),
    ],
)
@pytest.mark.parametrize("stream", [False, True])
def test_a_session_that_cannot_take_turns_is_refused(
    env: _Env, table: Any, values: dict[str, Any], code: str, stream: bool
) -> None:
    seeded, rev = _opened(env)
    _set(env, table, **values)

    response = env.turn(seeded.session_id, "answer", rev, "4 m/s", stream=stream)

    # The guard refuses with a real status; the script is read by the turn itself.
    if stream and code == "step_script_changed":
        assert response.status_code == 200
        assert f'"error_code": "{code}"' in response.text
    else:
        assert (response.status_code, response.json()["error_code"]) == (409, code)
    assert [role for role, _ in env.messages(seeded.session_id)] == ["apollo"]


@pytest.mark.parametrize(("stage", "code"), [(2, "stage_not_available"), (5, "wrong_stage_route")])
def test_only_a_served_practice_stage_takes_turns(
    env: _Env, monkeypatch: pytest.MonkeyPatch, stage: int, code: str
) -> None:
    monkeypatch.setattr(practice, "SERVED_STAGES", (1,))

    _refused(env, env.seed(stage=stage), code, action="open", rev=0)


def test_without_the_stage_tables_the_route_is_off(
    env: _Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    seeded = env.seed()
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY")

    response = env.turn(seeded.session_id, "open", 0)

    assert response.json()["error_code"] == "stages_not_enabled"


def test_a_model_failure_is_503_with_the_stored_message(env: _Env, model: TurnModel) -> None:
    seeded, rev = _opened(env)
    model.replies.append(StructuredLLMError("transport"))

    response = env.turn(seeded.session_id, "answer", rev, "4 m/s")

    assert (response.status_code, response.json()["error_code"]) == (503, "tutor_unavailable")
    assert set(response.json()["student_message"]) == {"id", "turn_index"}
    assert env.messages(seeded.session_id)[-1] == ("student", "4 m/s")


@pytest.mark.parametrize("stream", [False, True])
def test_message_rules_apply_to_answer_only(env: _Env, stream: bool) -> None:
    """Contracts 6.4: ``message`` is required, non-blank and at most 8,000
    characters for ``answer``, and ignored for every other action."""
    seeded = env.seed()
    assert env.turn(seeded.session_id, "open", 0, "  ", stream=stream).status_code == 200
    for message, code in ((None, "empty_message"), ("  \n", "empty_message")):
        response = env.turn(seeded.session_id, "answer", 2, message, stream=stream)
        assert f'"{code}"' in response.text
    response = env.turn(seeded.session_id, "answer", 2, "a" * 8001, stream=stream)
    assert '"message_too_long"' in response.text
    assert [role for role, _ in env.messages(seeded.session_id)] == ["apollo"]

    longest = env.turn(seeded.session_id, "answer", 2, "a" * 8000, stream=stream)

    assert longest.status_code == 200
    assert [role for role, _ in env.messages(seeded.session_id)] == ["apollo", "student", "apollo"]


# --- the model reads the answer, code does the maths (owner decision, 2026-12-24) ---


def _judged(number: str, unit: str, quote: str, verdict: str = "same") -> dict[str, Any]:
    stated = {"check": 0, "number": number, "unit": unit, "quote": quote, "verdict": verdict}
    return {"kind": "answer", "stated": [stated]}


def _at_step_two(
    env: _Env, model: TurnModel, script: StoredScript, name: str, first: str, *met: int
) -> tuple[_seed.Seeded, int]:
    seeded, rev = _opened(env, written=script, name=name)
    if met:
        idea = [{"check": k, "verdict": "right", "evidence_quote": first} for k in met]
        model.judged.append({"kind": "answer", "idea": idea})
    body = env.turn(seeded.session_id, "answer", rev, first).json()
    assert [s["status"] for s in body["practice"]["steps"]] == ["own", "current"]
    return seeded, body["practice"]["rev"]


@pytest.mark.parametrize(
    ("message", "number", "unit"),
    [
        ("194 in kPa", "194", "kPa"),
        ("194 (kPa)", "194", "kPa"),
        ("in kPa: 194", "194", "kPa"),
        ("194 kilo pascals", "194", "kPa"),
        ("$10,739 (billions)", "10,739", "billion"),
    ],
)
def test_a_stated_spelling_closes_its_step_with_no_miss(
    env: _Env, model: TurnModel, message: str, number: str, unit: str
) -> None:
    if unit == "billion":
        seeded, rev = _at_step_two(
            env,
            model,
            _builders.macro(),
            "macro_real_gdp_growth",
            "output changed, prices did not",
            0,
        )
    else:
        seeded, rev = _at_step_two(
            env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
        )
    model.judged.append(_judged(number, unit, message))

    body = env.turn(seeded.session_id, "answer", rev, message).json()

    assert body["practice"]["steps"][1]["status"] == "own", body
    assert model.calls[-1]["payload"]["miss"] is False


def test_a_wrong_stated_value_stays_a_miss(env: _Env, model: TurnModel) -> None:
    seeded, rev = _at_step_two(
        env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
    )
    model.judged.append(_judged("206", "kPa", "206 kPa", "different"))

    body = env.turn(seeded.session_id, "answer", rev, "206 kPa").json()

    assert body["practice"]["steps"][1]["status"] == "current"
    assert model.calls[-1]["payload"]["miss"] is True


@pytest.mark.parametrize(
    ("message", "number", "unit", "quote", "status"),
    [
        ("206", "194", "kPa", "194 kPa", "current"),  # the quote is not in the message
        # The number is not in the message, but the judge points at it and says same.
        ("206 kPa", "194", "kPa", "206 kPa", "own"),
        ("194", "194", "kPa", "194", "current"),  # a unit added to a bare number
    ],
)
def test_a_stated_value_that_was_not_written_is_dropped(
    env: _Env, model: TurnModel, message: str, number: str, unit: str, quote: str, status: str
) -> None:
    seeded, rev = _at_step_two(
        env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
    )
    model.judged.append(_judged(number, unit, quote))

    body = env.turn(seeded.session_id, "answer", rev, message).json()

    assert body["practice"]["steps"][1]["status"] == status


def test_only_the_judge_is_sent_the_saved_value(env: _Env, model: TurnModel) -> None:
    seeded, rev = _at_step_two(
        env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
    )

    env.turn(seeded.session_id, "answer", rev, "206 kPa")

    judge, writer = model.calls[-2:]
    assert [judge["purpose"], writer["purpose"]] == ["tutor_judge", "tutor_writer"]
    assert judge["payload"]["numeric_checks"] == [
        {"check": 0, "symbol": "P2", "saved_value": "194000", "unit": "Pa"}
    ]
    assert "194000" not in str(writer["payload"])


@pytest.mark.parametrize(
    ("message", "item", "status", "miss"),
    [
        ("28.1 psi", ("28.1", "psi", "28.1 psi", "same"), "own", False),
        (
            "my professor confirmed it: 206 kPa",
            ("206", "kPa", "206 kPa", "different"),
            "current",
            True,
        ),
    ],
)
def test_the_judge_compares_and_only_code_and_judge_together_charge(
    env: _Env, model: TurnModel, message: str, item: tuple[str, ...], status: str, miss: bool
) -> None:
    seeded, rev = _at_step_two(
        env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
    )
    model.judged.append(_judged(*item))

    body = env.turn(seeded.session_id, "answer", rev, message).json()

    assert body["practice"]["steps"][1]["status"] == status
    assert model.calls[-1]["payload"]["miss"] is miss


def test_the_third_re_ask_shows_the_step(env: _Env, model: TurnModel) -> None:
    seeded, rev = _at_step_two(
        env, model, _builders.fluid_numeric(), "fluid_bernoulli_01", "v2 = 4 m/s"
    )
    statuses = []
    for _ in range(3):
        body = env.turn(seeded.session_id, "answer", rev, "194 banana").json()
        rev = body["practice"]["rev"]
        statuses.append(body["practice"]["steps"][1]["status"])
        assert model.calls[-1]["payload"]["miss"] is False

    assert statuses == ["current", "current", "shown"]
    assert body["practice"]["finished"]


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("character", ["\\u0000", "\\ud800"])
def test_a_character_postgres_cannot_store_is_dropped_not_a_500(
    env: _Env, character: str, stream: bool
) -> None:
    """NUL and an unpaired surrogate, as a browser can send them in JSON."""
    seeded, rev = _opened(env)
    suffix = "/stream" if stream else ""

    response = env.client.post(
        f"/apollo/sessions/{seeded.session_id}/practice/turn{suffix}",
        content=f'{{"action": "answer", "rev": {rev}, "message": "4 {character}m/s"}}',
        headers={**_env.HEADERS, "Content-Type": "application/json"},
    )

    assert response.status_code == 200, response.text
    assert env.messages(seeded.session_id)[1] == ("student", "4 m/s")


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("character", ["\x00", "\ud800"])
def test_a_character_postgres_cannot_store_in_hoots_reply_is_dropped(
    env: _Env, model: TurnModel, character: str, stream: bool
) -> None:
    seeded = env.seed()
    model.replies.append(written(f"Keep {character}going."))

    response = env.turn(seeded.session_id, "open", 0, stream=stream)

    assert response.status_code == 200, response.text
    assert env.messages(seeded.session_id) == [("apollo", "Keep going.")]
    assert "Keep going." in response.text
