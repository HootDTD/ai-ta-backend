"""The "grade on reasoning" rule in the adjudication prompt (spec rule 18).

``reasoning_rule=True`` appends one block to the system prompt. Off, the build is
byte-identical to the one the sha256 pins describe.
"""

from __future__ import annotations

import hashlib
import inspect
import itertools
import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

from apollo.ontology import KGGraph, build_node
from apollo.overseer.reasoning_guard import REASONING_GATE_TEXT
from apollo.overseer.tests.test_transcript_coverage_wrongness import (
    _BASELINE_SCHEMA_ASIDE_SHA,
    _BASELINE_SCHEMA_NOENUM_SHA,
    _BASELINE_SCHEMA_SHA,
    _BASELINE_SYSTEM_SHA,
    _BASELINE_USER_SHA,
)
from apollo.overseer.transcript_coverage import (
    _REASONING_CREDIT_INSTRUCTION,
    REASONING_RULE_VERSION,
    build_system_prompt,
    build_transcript_grader_schema,
    build_user_message,
    compute_transcript_coverage,
    compute_transcript_coverage_with_spans,
)

pytestmark = pytest.mark.unit

_ITEMS = [
    {"id": "p1", "type": "procedure_step", "display_name": "Name the ante", "content": {}},
    {"id": "p2", "type": "condition", "display_name": "Name the drop outs", "content": {}},
]
_QUOTE = "The gap between the informed and uninformed widens."
_TRANSCRIPT = [("apollo", "Who ends up cut off?"), ("student", _QUOTE)]


@pytest.fixture(autouse=True)
def _reasoning_given(monkeypatch: pytest.MonkeyPatch) -> None:
    """These tests are about the grader's request; the gate before it has its own file."""

    async def states(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr("apollo.overseer.transcript_coverage._states_reasoning", states)


def _problem() -> SimpleNamespace:
    return SimpleNamespace(problem_text="Explain how information access became an economic ante.")


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _schema_sha(*args: Any, **kwargs: Any) -> str:
    return _sha(json.dumps(build_transcript_grader_schema(*args, **kwargs), sort_keys=True))


def _graph(*node_ids: str) -> KGGraph:
    return KGGraph(
        nodes=[
            build_node(
                node_type="procedure_step",
                node_id=node_id,
                attempt_id=1,
                source="reference",
                content={"action": f"Do {node_id}", "purpose": ""},
            )
            for node_id in node_ids
        ]
    )


def _response(*node_ids: str) -> SimpleNamespace:
    verdicts = [
        {
            "node_id": node_id,
            "covered": True,
            "credit": 0.85,
            "confidence": 0.9,
            "evidence_span": _QUOTE,
            "prompted": False,
            "corrected_later": False,
            "basis": "stated",
        }
        for node_id in node_ids
    ]
    content = json.dumps({"verdicts": verdicts})
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


def _client(*responses: SimpleNamespace) -> MagicMock:
    client = MagicMock()
    client.chat.completions.create.side_effect = list(responses)
    return client


def _requests(client: MagicMock) -> list[tuple[str, str, Any]]:
    """(system prompt, user message, schema) of every call, in order."""
    return [
        (
            call.kwargs["messages"][0]["content"],
            call.kwargs["messages"][1]["content"],
            call.kwargs["response_format"],
        )
        for call in client.chat.completions.create.call_args_list
    ]


async def _grade(client: MagicMock, graph: KGGraph, **kwargs: Any) -> Any:
    with patch("apollo.overseer.transcript_coverage.bounded_client", return_value=client):
        return await compute_transcript_coverage_with_spans(
            _TRANSCRIPT, graph, _problem(), **kwargs
        )


async def test_reasoning_rule_off_is_byte_identical() -> None:
    default_client, off_client = _client(_response("p1")), _client(_response("p1"))
    default = await _grade(default_client, _graph("p1"))
    off = await _grade(off_client, _graph("p1"), reasoning_rule=False)

    assert off == default
    assert _requests(off_client) == _requests(default_client)
    assert _schema_sha() == _BASELINE_SCHEMA_SHA
    assert _schema_sha(True) == _BASELINE_SCHEMA_ASIDE_SHA
    assert _schema_sha(credit_enum=False) == _BASELINE_SCHEMA_NOENUM_SHA
    assert _sha(build_system_prompt(_problem())) == _BASELINE_SYSTEM_SHA
    assert _sha(build_system_prompt(_problem(), reasoning_rule=False)) == _BASELINE_SYSTEM_SHA
    assert _sha(build_user_message(_problem(), _ITEMS, _TRANSCRIPT)) == _BASELINE_USER_SHA


@pytest.mark.parametrize(
    "evidence, asides, tally, wrongness", list(itertools.product((False, True), repeat=4))
)
def test_on_prompt_is_the_off_prompt_plus_the_block_for_every_frame_combination(
    evidence: bool, asides: bool, tally: bool, wrongness: bool
) -> None:
    frames: dict[str, Any] = {
        "course_evidence": "[1] excerpt" if evidence else None,
        "hoot_asides": ("Hoot said this",) if asides else (),
        "tally_context": (
            [{"node_id": "p1", "state": "understood", "times_asked": 1}] if tally else None
        ),
        "wrongness_candidates": {"p2": _QUOTE} if wrongness else None,
        "reference_items": _ITEMS,
    }
    off = build_system_prompt(_problem(), **frames)
    on = build_system_prompt(_problem(), reasoning_rule=True, **frames)

    assert on == off + _REASONING_CREDIT_INSTRUCTION


async def test_rule_on_leaves_user_message_schema_and_coverage_unchanged() -> None:
    off_client, on_client = _client(_response("p1")), _client(_response("p1"))
    off = await _grade(off_client, _graph("p1"))
    on = await _grade(on_client, _graph("p1"), reasoning_rule=True)

    [(off_system, off_user, off_schema)] = _requests(off_client)
    [(on_system, on_user, on_schema)] = _requests(on_client)
    assert on_system == off_system + _REASONING_CREDIT_INSTRUCTION
    assert (on_user, on_schema) == (off_user, off_schema)
    assert on == off


async def test_readjudication_for_a_missing_verdict_keeps_the_rule() -> None:
    client = _client(_response("p1"), _response("p2"))
    coverage, _spans = await _grade(client, _graph("p1", "p2"), reasoning_rule=True)

    systems = [system for system, _user, _schema in _requests(client)]
    assert len(systems) == 2
    assert all(system.endswith(_REASONING_CREDIT_INSTRUCTION) for system in systems)
    assert coverage["procedure_scores"] == {"p1": 0.85, "p2": 0.85}


@pytest.mark.parametrize(
    "entrypoint", [compute_transcript_coverage, compute_transcript_coverage_with_spans]
)
async def test_rule_off_adds_the_block_to_no_call_of_either_entry_point(
    entrypoint: Callable[..., Any],
) -> None:
    runs = []
    for kwargs in ({}, {"reasoning_rule": False}):
        # p2 gets no verdict at first, so the re-adjudication call is covered too.
        client = _client(_response("p1"), _response("p2"))
        with patch("apollo.overseer.transcript_coverage.bounded_client", return_value=client):
            result = await entrypoint(_TRANSCRIPT, _graph("p1", "p2"), _problem(), **kwargs)
        runs.append((result, _requests(client)))

    default, off = runs
    assert off == default
    assert len(off[1]) == 2
    assert not any(_REASONING_CREDIT_INSTRUCTION in system for system, _u, _s in off[1])


async def test_verdict_only_twin_accepts_the_rule() -> None:
    client = _client(_response("p1"))
    with patch("apollo.overseer.transcript_coverage.bounded_client", return_value=client):
        await compute_transcript_coverage(
            _TRANSCRIPT, _graph("p1"), _problem(), reasoning_rule=True
        )

    [(system, _user, _schema)] = _requests(client)
    assert system.endswith(_REASONING_CREDIT_INSTRUCTION)


def test_block_covers_both_patterns_and_names_what_it_overrides() -> None:
    block = _REASONING_CREDIT_INSTRUCTION
    for clause in (
        "conflicts with the credit guidance or the calibration examples above, follow this",
        "WRONG NUMBER:",
        "It is not a contradiction of the item",
        "Score such an item 1.0, or 0.85",
        "a wrong formula, a wrong relationship, a reversed direction",
        "BARE RESULT:",
        "earns exactly 0 for every item",
        "Never give 0.3 or 0.6 for a bare result",
        "An earlier judgement that an item was understood does not change this",
        "NOT A LENGTH RULE:",
        "over the whole dialogue",
    ):
        assert clause in block, clause
    # The version a grade records is derived from the wording it was graded under.
    assert REASONING_RULE_VERSION == _sha(block + REASONING_GATE_TEXT)[:12]


def test_reasoning_block_is_the_measured_wording() -> None:
    # Changing either wording needs a new replay: the report under docs/_archive/experiments/
    # was measured on exactly these bytes.
    assert _sha(_REASONING_CREDIT_INSTRUCTION) == (
        "aeef526e8263b419bbe189865e79c2b61874727fdab6e06494b2f7d0532a7fb2"
    )
    assert _sha(REASONING_GATE_TEXT) == (
        "20683a7424b04f9990142190282a29c457b81c29103a35dbda8c3ece0e0fa07a"
    )
    assert REASONING_RULE_VERSION == "f0aefb573fd6"


def test_block_names_no_optional_data_block_and_quotes_no_student() -> None:
    block = _REASONING_CREDIT_INSTRUCTION
    for data_block in (
        "LIVE TUTOR TALLY",
        "FLAGGED CLAIMS",
        "COURSE EVIDENCE",
        "HOOT LOOKUP ANSWERS",
    ):
        assert data_block not in block, data_block
    for verbatim in (
        "the gap between the informed and uninformed widens",
        "not sure",
        "the four ethical issues are",
        "who is picasso",
    ):
        assert verbatim not in block.lower(), verbatim


@pytest.mark.parametrize(
    "entrypoint",
    [build_system_prompt, compute_transcript_coverage, compute_transcript_coverage_with_spans],
)
def test_entrypoint_signature_accepts_reasoning_rule_keyword_only_default_false(
    entrypoint: Callable[..., Any],
) -> None:
    parameter = inspect.signature(entrypoint).parameters["reasoning_rule"]

    assert parameter.kind is inspect.Parameter.KEYWORD_ONLY
    assert parameter.default is False
