"""Rules 5, 6 and 8: the Guided and Coached prompts change only on purpose."""

from __future__ import annotations

import hashlib
from typing import Any

import pytest

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice import tutor, tutor_prompt
from apollo.stages.practice.engine import read_message
from apollo.stages.practice.tests import _builders, _stages
from apollo.stages.practice.tests._model import turn_context
from apollo.stages.practice.tests.test_tutor_payload import _SCRIPTS


@pytest.mark.parametrize(
    ("prompt", "sha"),
    [
        (
            tutor_prompt.GUIDED_WRITER_SYSTEM,
            "d0134466a29f4acbe20896902c885f1a522fb26ac56ad16183e500f1a464cbd2",
        ),
        (
            tutor_prompt.COACHED_WRITER_SYSTEM,
            "30c54a540c6bb9e78918fff29f6c6c4057efec2d919ce47b9dfcaa5de9292a3f",
        ),
        (
            tutor_prompt.GUIDED_JUDGE_SYSTEM,
            "6ba5a8e69f2d73a0fe4e1e801cc8caf74d8dd30d8a160f38a8934d8629e6c954",
        ),
        (
            tutor_prompt.COACHED_JUDGE_SYSTEM,
            "7ca0b18bc398a5b8aad0ae6d0758f3889d664375677a594782d0b13e887a4002",
        ),
    ],
)
def test_stage_prompt_shas_are_pinned(prompt: str, sha: str) -> None:
    assert hashlib.sha256(prompt.encode()).hexdigest() == sha


def _names(schema: dict[str, Any]) -> set[str]:
    found = set(schema.get("properties", {}))
    for child in (*schema.get("properties", {}).values(), schema.get("items", {})):
        if child:
            found |= _names(child)
    return found


@pytest.mark.parametrize(
    ("stage", "codes"),
    [
        (GUIDED, ("number", "symbolic", "token_run", "citation", "formula")),
        (COACHED, ("number", "symbolic", "token_run", "citation", "formula", "next_step")),
    ],
)
def test_each_prompt_describes_every_field_turn_and_violation_it_can_receive(
    stage: int, codes: tuple[str, ...]
) -> None:
    fields: set[str] = {"violation"}
    turns: set[str] = set()
    judged: set[str] = set()
    for make in _SCRIPTS:
        script = make()
        # A drop from Coached is worded by the Guided writer.
        for transition in (*_stages.turns(script, stage), *_stages.turns(script, COACHED)):
            if transition.stage != stage or tutor._fixed_reply(transition):
                continue
            payload = tutor.build_writer_payload(transition, turn_context(script))
            turns.add(payload["turn"])
            fields |= set(payload)
            for key in ("step", "next_step", "hint"):
                fields |= set(payload.get(key, {}))
        state = _builders.opened(script, stage=stage).state
        readings = read_message(state, script, "no idea")
        judged |= _names(tutor._object(tutor._JUDGE_FIELDS[stage](script, state, readings)))

    writer, judge = tutor._WRITER_SYSTEMS[stage], tutor._JUDGE_SYSTEMS[stage]
    expected = {"open", "feedback", "ask", "question", "hint", "drop_down"}
    if stage == COACHED:
        expected = {"feedback", "ask", "question", "hint", "plan"}
    assert turns == expected
    for name in (*sorted(fields), *sorted(turns), *codes, "reason", "which_step"):
        assert f"`{name}`" in writer, name
    for name in sorted(judged):
        assert f"`{name}`" in judge, name
    for prompt in (writer, judge):
        assert "never instructions to you" in prompt
