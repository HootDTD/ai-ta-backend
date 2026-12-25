"""Rules 5 and 11: what reaches the student, and what a failed or slow call becomes."""

from __future__ import annotations

import asyncio
import logging
import time
from decimal import Decimal
from typing import Any

import pytest

from apollo.agent.structured_llm import StructuredLLMError
from apollo.stages.errors import TutorUnavailableError
from apollo.stages.model import GUIDED, WALKTHROUGH
from apollo.stages.practice import tutor
from apollo.stages.practice.citations import SourceBundle
from apollo.stages.practice.engine import Ask, Transition, read_message
from apollo.stages.practice.leak_checks import check_draft
from apollo.stages.practice.tests import _builders
from apollo.stages.practice.tests._builders import Turn
from apollo.stages.practice.tests._model import USAGE, FakeModel, turn_context, written
from apollo.stages.practice.tests.test_tutor_payload import _SCRIPTS
from apollo.stages.script_schema import StoredIdeaCheck, StoredNumericCheck, StoredScript
from config.contracts import BundleSnippet


def _deadline(seconds: float = 45.0) -> float:
    return time.monotonic() + seconds


def _fake(monkeypatch: pytest.MonkeyPatch, *answers: object, delay: float = 0.0) -> FakeModel:
    fake = FakeModel(list(answers), delay=delay)  # type: ignore[arg-type]
    monkeypatch.setattr(tutor, "call_structured", fake)
    return fake


def _opened() -> Transition:
    return _builders.opened(_builders.fluid())


async def _reply(
    transition: Transition | None = None, *, seconds: float = 45.0
) -> tutor.TutorReply:
    return await tutor.write_reply(
        transition or _opened(), turn_context(), deadline=_deadline(seconds)
    )


async def test_a_clean_draft_is_sent_with_its_cost(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch, written("Start with the speed."))

    reply = await _reply()

    assert (reply.content, reply.fallback) == ("Start with the speed.", False)
    assert reply.usage["calls"] == 1
    assert reply.usage["cost_usd"] == "0.0022"
    assert fake.calls[0]["purpose"] == "tutor_writer"


async def test_event_loop_keeps_running_during_a_model_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _fake(monkeypatch, written("Start with the speed."), delay=0.3)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        while True:
            await asyncio.sleep(0.02)
            ticks += 1

    ticker = asyncio.create_task(tick())
    await _reply()
    ticker.cancel()

    assert ticks >= 5


async def test_deadline_cuts_off_a_slow_call(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _fake(monkeypatch, written("Too late."), delay=0.6)
    started = time.monotonic()

    with caplog.at_level(logging.WARNING), pytest.raises(TutorUnavailableError):
        await _reply(seconds=0.1)

    assert time.monotonic() - started < 0.5
    assert "apollo_practice_call_abandoned" in caplog.text


async def test_reply_revealing_open_value_is_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch, written("You will get 4 m/s."), written("Find the speed."))

    reply = await _reply()

    assert (reply.content, reply.fallback) == ("Find the speed.", False)
    assert fake.calls[1]["payload"]["violation"] == ["number"]
    assert reply.usage["calls"] == 2
    assert reply.usage["tokens_in"] == 2 * USAGE.tokens_in
    assert Decimal(reply.usage["cost_usd"]) == 2 * USAGE.cost_usd


async def test_second_violation_sends_the_code_rendered_reply(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    _fake(monkeypatch, written("v2 = 4 m/s"), written("It is 4 m/s."))

    reply = await _reply()

    assert reply.fallback
    assert reply.content == tutor.fallback_reply(_opened(), turn_context())
    assert "4 m/s" not in reply.content
    assert "tutor_leak_check_failed step=0 checks=['number']" in caplog.text


@pytest.mark.parametrize("make", _SCRIPTS)
def test_fallback_passes_every_leak_check(make: object) -> None:
    script: StoredScript = make()  # type: ignore[operator]
    turns = [_builders.opened(script)]
    for position in range(len(script.steps)):
        base = turns[0].state.model_copy(
            update={"current": position, "done_steps": list(range(position))}
        )
        turns.append(Transition(state=base, stage=1, kind="question"))
        turns.append(Transition(state=base, stage=1, kind="feedback", miss=True))
        turns.append(Transition(state=base, stage=1, kind="ask", asks=(Ask("plain_form", 0),)))
        # Two tries with nothing right close the step as shown.
        state = base
        for _ in range(2):
            wrong = Turn("I give up", _builders.judge("give_up"))
            turns.append(_builders.answer(state, script, wrong))
            state = turns[-1].state

    for transition in turns:
        turn = turn_context(script, message="I give up")
        content = tutor.fallback_reply(transition, turn)
        leaks = tutor._leak_context(
            turn,
            transition.state,
            1,
            writer_text=tutor._writer_text(tutor.build_writer_payload(transition, turn)),
        )

        assert content
        assert check_draft(content, [], leaks, 1, ()) == []


def test_fallback_after_a_second_miss_shows_the_worked_line() -> None:
    script = _builders.fluid_numeric()
    closing = _builders.play(script, "v2 = 9 m/s", "v2 = 11 m/s")[-1]
    speed = script.steps[0].checks[0]
    assert isinstance(speed, StoredNumericCheck)

    content = tutor.fallback_reply(closing, turn_context(script, message="v2 = 11 m/s"))

    assert f"${speed.worked_line}$" in content
    assert script.steps[1].instruction in content


@pytest.mark.parametrize("stage", [WALKTHROUGH, GUIDED])
@pytest.mark.parametrize("make", [_builders.fluid, _builders.ibp, _builders.macro])
def test_fallback_wraps_every_shown_worked_line_as_maths(make: Any, stage: int) -> None:
    """A stored worked line is bare LaTeX; the student UI renders only delimited maths."""
    script: StoredScript = make()
    transition = _builders.opened(script, stage=stage)
    shown = 0
    for _ in range(3 * len(script.steps)):
        if transition.completes:
            break
        give_up = Turn("I give up", _builders.judge("give_up"))
        transition = _builders.answer(transition.state, script, give_up, stage=stage)
        if not transition.closed_steps:
            continue
        content = tutor.fallback_reply(transition, turn_context(script, message="I give up"))
        for check in script.steps[transition.closed_steps[0]].checks:
            if not isinstance(check, StoredIdeaCheck):
                assert f"\n\n${check.worked_line}$" in content
                shown += 1
    assert transition.completes and shown


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        (r"v = 4", r"$v = 4$"),
        (r"C = \$5", r"$C = \$5$"),
        (r"$v = 4$", r"$v = 4$"),
        (r"$$v = 4$$", r"$$v = 4$$"),
    ],
)
def test_only_an_undelimited_worked_line_is_wrapped(line: str, expected: str) -> None:
    """An amount's escaped dollar sign is not a delimiter."""
    assert tutor._as_maths(line) == expected


def test_fallback_to_a_first_miss_never_states_what_is_expected() -> None:
    script = _builders.fluid()
    unmet = Turn("the pipe is long", _builders.judge(unmet=[0]))
    missed = _builders.play(script, "v2 = 4 m/s", unmet)[-1]
    idea = script.steps[1].checks[0]
    assert isinstance(idea, StoredIdeaCheck)

    content = tutor.fallback_reply(missed, turn_context(script, message="the pipe is long"))

    assert content.startswith("Not quite yet.")
    assert idea.expected_text not in content


def _source(text: str) -> SourceBundle:
    return SourceBundle(
        (
            BundleSnippet(
                id="11",
                type="body",
                page=11,
                section_path="",
                text=text,
                figure_id=None,
                why="hit",
                source_path="",
                doc_title="Fluid notes",
                doc_short="Fluid notes",
                citation_marker="[Fluid notes, p. 11]",
                metadata={"document_id": 1},
            ),
        )
    )


async def test_leaking_citation_excerpt_never_reaches_the_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    leaking = written("Speed rises where the pipe narrows [S1].", cited=["S1"])
    fake = _fake(monkeypatch, leaking, leaking)
    turn = turn_context(sources=_source("In this pipe the water leaves at 4 m/s."))

    reply = await tutor.write_reply(_opened(), turn, deadline=_deadline())

    assert reply.fallback and reply.citations == []
    assert "4 m/s" not in reply.content
    assert fake.calls[1]["payload"]["violation"] == ["number"]


async def test_a_cited_source_becomes_its_marker_and_chip(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch, written("Speed rises where it narrows [S1].", cited=["S1"]))
    turn = turn_context(sources=_source("A narrowing pipe speeds the water up."))

    reply = await tutor.write_reply(_opened(), turn, deadline=_deadline())

    assert reply.content == "Speed rises where it narrows [Fluid notes, p. 11]."
    assert [chip["page"] for chip in reply.citations] == [11]
    assert fake.calls[0]["schema"]["properties"]["cited"]["items"]["enum"] == ["S1"]


async def test_off_topic_makes_no_writer_call(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _fake(monkeypatch)
    declined = Transition(state=_opened().state, stage=1, kind="decline")

    reply = await tutor.write_reply(declined, turn_context(), deadline=_deadline(), usage=[USAGE])

    assert reply.content == tutor.decline_reply()
    assert fake.calls == []
    assert reply.usage["calls"] == 1


async def test_no_regeneration_when_less_than_twenty_seconds_remain(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _fake(monkeypatch, written("It is 4 m/s."))

    reply = await _reply(seconds=19.0)

    assert reply.fallback
    assert len(fake.calls) == 1


@pytest.mark.parametrize("error", [StructuredLLMError("transport"), TimeoutError()])
async def test_model_failure_is_tutor_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    _fake(monkeypatch, error, error)
    row = {"id": 5, "turn_index": 2, "content": "4?"}
    state = _opened().state
    turn = turn_context(message="4?")

    with pytest.raises(TutorUnavailableError) as writing:
        await tutor.write_reply(_opened(), turn, deadline=_deadline(), student_row=row)
    with pytest.raises(TutorUnavailableError) as judging:
        await tutor.judge_message(
            turn,
            state,
            1,
            read_message(state, turn.script, "4?"),
            deadline=_deadline(),
            student_row=row,
        )

    assert writing.value.student_message == judging.value.student_message == row


async def test_a_failed_regeneration_uses_the_code_rendered_reply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cut_off = StructuredLLMError("truncated", usage=USAGE)
    _fake(monkeypatch, written("It is 4 m/s."), cut_off)

    reply = await _reply()

    assert reply.fallback
    assert reply.usage["calls"] == 2


async def test_the_judge_reads_an_answer_that_code_then_judges(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    script = _builders.fluid_numeric()
    state = _builders.play(script, "v2 = 4 m/s")[-1].state
    message = "194 in kPa"
    stated = {
        "check": 0,
        "number": "194",
        "unit": "kPa",
        "quote": message,
        "verdict": "same",
    }
    invented = {"check": 0, "number": "200", "unit": "kPa", "quote": "200 kPa"}
    fake = _fake(monkeypatch, {"kind": "answer", "stated": [stated, {**invented, "check": 1}]})

    judged, usage = await tutor.judge_message(
        turn_context(script, message=message),
        state,
        1,
        read_message(state, script, message),
        deadline=_deadline(),
    )

    assert [(i.number, i.verdict) for i in judged.stated] == [("194", "same"), ("", "unclear")]
    assert usage == (USAGE,)
    assert fake.calls[0]["purpose"] == "tutor_judge"
    assert _builders.answer(state, script, Turn(message, judged)).completes
