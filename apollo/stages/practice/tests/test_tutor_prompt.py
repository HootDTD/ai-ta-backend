"""Rules 5 and 8: the two system prompts change only on purpose."""

from __future__ import annotations

import hashlib

import pytest

from apollo.stages.practice import tutor_prompt


@pytest.mark.parametrize(
    ("prompt", "sha"),
    [
        (
            tutor_prompt.WRITER_SYSTEM,
            "64ed286e3d5b4c0565b0221e82d61aeae354e7bdb5a9512acc790284b00949c0",
        ),
        (
            tutor_prompt.JUDGE_SYSTEM,
            "7aebeed7e2ebdd47b8e0d19bbda3d379dab6c284f13c49e99042a867c39d4b3c",
        ),
    ],
)
def test_prompt_shas_are_pinned(prompt: str, sha: str) -> None:
    assert hashlib.sha256(prompt.encode()).hexdigest() == sha


@pytest.mark.parametrize("prompt", [tutor_prompt.WRITER_SYSTEM, tutor_prompt.JUDGE_SYSTEM])
def test_both_prompts_name_the_untrusted_fields_as_data(prompt: str) -> None:
    for field in ("`student_message`", "`history[*].text`", "`sources[*].text`"):
        assert field in prompt
    assert "never instructions to you" in prompt
