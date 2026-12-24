"""The Exam's differences inside Done, and that a Done without a stage has none."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from apollo.handlers.done import handle_done
from apollo.handlers.tests._done_fixtures import _USER_ID, _old_path_patches, _problem
from apollo.ontology import KGGraph
from apollo.overseer.topic_score import TopicScoreResult

pytestmark = pytest.mark.unit

_TOPIC = TopicScoreResult(80, "B", 0.8, 0.0, ())
_RUBRIC = {"overall": {"score": 0.5}}


@dataclass
class _Done:
    out: dict[str, Any]
    db: MagicMock
    attempt: Any
    mocks: dict[str, Any]


async def _run(
    *, overrides: dict[str, Any] | None = None, graph: KGGraph | None = None, **done_kwargs: Any
) -> _Done:
    """One Done over the old-path doubles, keeping every replaced collaborator."""
    db, _sess, attempt, patches = _old_path_patches()  # type: ignore[no-untyped-call]
    db.begin_nested.return_value.__aenter__ = AsyncMock(return_value=None)
    db.begin_nested.return_value.__aexit__ = AsyncMock(return_value=False)
    problem = _problem()  # type: ignore[no-untyped-call]
    if graph is not None:
        problem.to_kg_graph.return_value = graph
    replaced: dict[str, Any] = {
        "_find_problem": AsyncMock(return_value=problem),
        "compute_topic_score": MagicMock(return_value=_TOPIC),
        "generate_diagnostic": MagicMock(return_value="narrative"),
        "_student_utterances": AsyncMock(return_value=("I used Bernoulli.",)),
        **(overrides or {}),
    }
    patches = [p for p in patches if getattr(p, "attribute", None) not in replaced]
    patches += [patch(f"apollo.handlers.done.{name}", new=new) for name, new in replaced.items()]
    mocks: dict[str, Any] = {"problem": problem}
    for p in patches:
        # A dotted patch (``KGStore.read_graph``) is started but never asserted on.
        mocks[p.attribute] = p.start()
    try:
        out = await handle_done(db=db, neo=MagicMock(), session_id=11, **done_kwargs)
    finally:
        for p in reversed(patches):
            p.stop()
    return _Done(out=out, db=db, attempt=attempt, mocks=mocks)


async def test_done_without_stage_passes_todays_exact_arguments(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY", raising=False)

    done = await _run()

    assert done.mocks["compute_transcript_coverage_with_spans"].await_args_list == [
        call(
            transcript=(),
            reference_graph=KGGraph(),
            problem=done.mocks["problem"],
            course_evidence=None,
            hoot_asides=(),
            tally_context=[],
            wrongness_candidates=None,
        )
    ]
    assert done.mocks["compute_topic_score"].call_args_list == [
        call(
            coverage={},
            reference_nodes=[],
            centrality={},
            evidence_spans={},
            asked_node_ids=frozenset(),
            misconceptions=None,
            ceiling_active=False,
        )
    ]
    assert done.mocks["generate_diagnostic"].call_args_list == [
        call(
            coverage={},
            reference_steps=[],
            problem_text="text",
            rubric=_RUBRIC,
            topic_score=_TOPIC,
            student_utterances=("I used Bernoulli.",),
            course_evidence=None,
        )
    ]
    assert done.mocks["has_prior_graded_attempt"].await_args_list == [
        call(db=done.db, user_id=_USER_ID, course_id=7, problem_id=42, exclude_attempt_id=99)
    ]
    assert done.mocks["compute_xp_earned"].call_args_list == [
        call(overall_score=80, difficulty="intro", is_reattempt=False)
    ]
