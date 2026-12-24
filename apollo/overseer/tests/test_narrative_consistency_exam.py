"""The Exam wording of the sentences code writes into the feedback.

An Exam student wrote alone, so no code-written sentence may speak of Apollo or
of teaching. Without ``exam`` every sentence stays as it was.
"""

from __future__ import annotations

import json
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apollo.overseer import diagnostic
from apollo.overseer.narrative_consistency import enforce_narrative_consistency
from apollo.overseer.topic_score import TopicCredit, TopicScoreResult

pytestmark = pytest.mark.unit


def _topic(key: str, credit: float, *, weight: float = 1.0, name: str = "") -> TopicCredit:
    return TopicCredit(
        canonical_key=key,
        display_name=name or f"idea {key}",
        credit=credit,
        status="missing" if credit == 0 else "covered",
        weight=weight,
        misconceptions=(),
    )


def _feedback(
    *keys: str, headline: str = "", next_step: str = "", note: str = ""
) -> dict[str, Any]:
    return {
        "headline": headline,
        "topic_feedback": [{"canonical_key": key, "note": note, "quote": None} for key in keys],
        "recap": [],
        "next_step": next_step,
    }


def _notes(payload: dict[str, Any]) -> list[str]:
    return [item["note"] for item in payload["topic_feedback"]]


# Two quoted names fit the reveal budget, so the third and fourth go unquoted.
_MISSED = (
    _topic("a", 0.0, name="mass is conserved"),
    _topic("b", 0.0, name="flow is steady", weight=0.5),
    _topic("c", 0.0, weight=0.4),
    _topic("d", 0.3, weight=0.5),
    _topic("e", 0.0, weight=0.0),
)
_PRAISE = "Great work on mass is conserved."
_CASES: dict[str, tuple[tuple[TopicCredit, ...], dict[str, Any]]] = {
    "every gap, praise-only headline": (
        _MISSED,
        _feedback("a", "b", "c", "d", "e", headline=_PRAISE, next_step=_PRAISE, note=_PRAISE),
    ),
    # The note already quotes the only missed name, so the next step repeats none.
    "next step without a quote": (
        (_topic("a", 0.0, name="mass is conserved"),),
        _feedback("a", next_step=_PRAISE),
    ),
    # The notes name their own gaps, so the next step is free to quote one.
    "next step with a quote": (
        (_topic("a", 0.0, name="mass is conserved"),),
        _feedback("a", next_step=_PRAISE, note="This is still missing."),
    ),
    "partial gap with its name": (
        (_topic("a", 0.3, name="density stays fixed"),),
        _feedback("a"),
    ),
    "everything credited, empty prose": ((_topic("a", 1.0),), _feedback("a", note="Clear.")),
}


def test_consistency_without_exam_is_byte_identical() -> None:
    served = {
        name: enforce_narrative_consistency(feedback, topics=topics)
        for name, (topics, feedback) in _CASES.items()
    }

    every = served["every gap, praise-only headline"]
    assert every["headline"] == "Here is what Apollo did not get from your teaching yet."
    assert _notes(every) == [
        'Apollo never got this from your teaching: "mass is conserved" — walk through it '
        "explicitly next time.",
        'Apollo never got this from your teaching: "flow is steady" — walk through it '
        "explicitly next time.",
        "Apollo never got this idea from your teaching — walk through it explicitly next time.",
        "Only part of this landed — make the rest explicit next time.",
        "Apollo did not ask about this one, so it did not count toward your grade.",
    ]
    assert served["next step without a quote"]["next_step"] == (
        "Teach the idea Apollo did not get back in your own words, start to finish."
    )
    assert served["next step with a quote"]["next_step"] == (
        'Walk Apollo through this in your own words: "mass is conserved".'
    )
    assert _notes(served["partial gap with its name"]) == [
        'Only part of this landed: "density stays fixed" — make the rest explicit next time.'
    ]
    credited = served["everything credited, empty prose"]
    assert credited["headline"] == "Here is how your explanation landed."
    assert credited["next_step"] == (
        "Teach this one again from memory and see how much you can add without your notes."
    )


def test_exam_sentences_never_mention_apollo_or_teaching() -> None:
    served = {
        name: enforce_narrative_consistency(feedback, topics=topics, exam=True)
        for name, (topics, feedback) in _CASES.items()
    }

    for payload in served.values():
        text = json.dumps(payload).lower()
        assert "apollo" not in text
        assert "teach" not in text
    every = served["every gap, praise-only headline"]
    assert every["headline"] == "Here is what your explanation did not cover yet."
    assert _notes(every) == [
        'Your explanation never covered this: "mass is conserved" — walk through it explicitly '
        "next time.",
        'Your explanation never covered this: "flow is steady" — walk through it explicitly '
        "next time.",
        "Your explanation never covered this idea — walk through it explicitly next time.",
        "Only part of this landed — make the rest explicit next time.",
        "This one did not count toward your grade.",
    ]
    assert served["next step without a quote"]["next_step"] == (
        "Write out the idea your explanation did not cover, in your own words, start to finish."
    )
    assert served["next step with a quote"]["next_step"] == (
        'Work this into your explanation in your own words: "mass is conserved".'
    )
    assert _notes(served["partial gap with its name"]) == [
        'Only part of this landed: "density stays fixed" — make the rest explicit next time.'
    ]
    credited = served["everything credited, empty prose"]
    assert credited["headline"] == "Here is how your explanation landed."
    assert credited["next_step"] == (
        "Write this one again from memory and see how much you can add without your notes."
    )


@pytest.mark.parametrize("case", _CASES)
def test_exam_consistency_is_idempotent(case: str) -> None:
    """A sentence that did not read as naming a gap would be appended twice."""
    topics, feedback = _CASES[case]
    once = enforce_narrative_consistency(feedback, topics=topics, exam=True)
    assert enforce_narrative_consistency(once, topics=topics, exam=True) == once


def test_generate_diagnostic_serves_the_exam_sentences() -> None:
    reply = json.dumps(
        {
            "headline": "You set up the problem.",
            "topic_feedback": [{"canonical_key": "a", "note": "", "quote": None}],
            "next_step": "Show the continuity step.",
        }
    )
    client = MagicMock()
    client.chat.completions.create.return_value = MagicMock(
        choices=[MagicMock(message=MagicMock(content=reply))]
    )

    with patch.object(diagnostic, "bounded_client", return_value=client):
        _, feedback = diagnostic.generate_diagnostic(
            coverage={},
            reference_steps=[],
            problem_text="Water flows.",
            rubric={},
            topic_score=TopicScoreResult(
                score=0,
                letter="F",
                coverage_component=0.0,
                misconception_dock=0.0,
                topics=(_topic("a", 0.0, name="mass is conserved"),),
            ),
            exam=True,
        )

    assert feedback is not None
    assert _notes(feedback)[0].startswith("Your explanation never covered this")
