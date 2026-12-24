"""The Exam wording of the feedback prompt (stages contract section 7, item 7).

An Exam student wrote alone, so the writer must not be told that the student
taught Apollo. Without ``exam`` the prompt and the calls stay as they were.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apollo.overseer import diagnostic
from apollo.overseer.topic_narrative import build_topic_narrative_prompt
from apollo.overseer.topic_score import TopicCredit, TopicScoreResult

pytestmark = pytest.mark.unit

# sha256 of the whole plain system prompt, recorded before the Exam wording existed.
_PLAIN_SYSTEM_DIGEST = "fc1ba0805597c8f8e077ebeff4889ddcc6a49c8ca2d4841ec6125d00e8a300ad"

_TAUGHT_OPENING = (
    "You write feedback directly to a student who just taught Apollo how\nto solve a problem."
)
_EXAM_OPENING = (
    "You write feedback directly to a student who just wrote a complete explanation of how\n"
    "to solve a problem in an exam, with no help. Wherever the rules below mention Apollo or\n"
    'teaching, say "your explanation" instead, and never mention Apollo or teaching.'
)

_RUBRIC: dict[str, Any] = {"overall": {"score": 0, "letter": "F"}}
_REPLY = json.dumps(
    {
        "headline": "You set up the problem.",
        "topic_feedback": [
            {"canonical_key": "p1", "note": "Make the continuity step explicit.", "quote": None}
        ],
        "next_step": "Show how continuity connects the two states.",
    }
)


def _topic_score() -> TopicScoreResult:
    return TopicScoreResult(
        score=0,
        letter="F",
        coverage_component=0.0,
        misconception_dock=0.0,
        topics=(
            TopicCredit(
                canonical_key="p1",
                display_name="apply continuity",
                credit=0.0,
                status="missing",
                weight=1.0,
                misconceptions=(),
            ),
        ),
    )


def _client() -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content=_REPLY))]
    )
    return client


def _generate(**extra: Any) -> tuple[str, dict[str, Any] | None]:
    return diagnostic.generate_diagnostic(
        coverage={},
        reference_steps=[],
        problem_text="Water flows.",
        rubric=_RUBRIC,
        topic_score=_topic_score(),
        **extra,
    )


def test_prompt_without_exam_is_byte_identical() -> None:
    system, _ = build_topic_narrative_prompt(_topic_score(), problem_text="Water flows.")
    assert hashlib.sha256(system.encode("utf-8")).hexdigest() == _PLAIN_SYSTEM_DIGEST


def test_exam_swaps_only_the_opening() -> None:
    plain_system, plain_user = build_topic_narrative_prompt(
        _topic_score(), problem_text="Water flows."
    )
    exam_system, exam_user = build_topic_narrative_prompt(
        _topic_score(), problem_text="Water flows.", exam=True
    )

    assert plain_system.startswith(_TAUGHT_OPENING)
    assert exam_system == _EXAM_OPENING + plain_system.removeprefix(_TAUGHT_OPENING)
    assert exam_user == plain_user


def test_generate_diagnostic_passes_exam_through() -> None:
    client = _client()
    with patch.object(diagnostic, "bounded_client", return_value=client):
        _generate(exam=True)

    messages = client.chat.completions.create.call_args.kwargs["messages"]
    assert messages[0]["content"].startswith(_EXAM_OPENING)


def test_generate_diagnostic_without_exam_passes_no_new_keyword() -> None:
    """Test doubles written against today's signatures must keep working."""

    def todays_builder(
        result: TopicScoreResult,
        *,
        problem_text: str,
        student_utterances: tuple[str, ...] = (),
        course_evidence: str | None = None,
    ) -> tuple[str, str]:
        return "system", "user"

    def todays_gate(feedback: dict[str, Any], *, topics: tuple[TopicCredit, ...]) -> dict[str, Any]:
        return feedback

    with (
        patch.object(diagnostic, "bounded_client", return_value=_client()),
        patch.object(diagnostic, "build_topic_narrative_prompt", new=todays_builder),
        patch.object(diagnostic, "enforce_narrative_consistency", new=todays_gate),
    ):
        _, feedback = _generate()
    assert feedback is not None

    with patch.object(diagnostic, "_generate_diagnostic", return_value=("n", None)) as inner:
        _generate()
    assert "exam" not in inner.call_args.kwargs
