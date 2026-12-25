"""The Exam's differences inside Done, and that a Done without a stage has none."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, call, patch

import pytest

from apollo.errors import CoverageGradingError
from apollo.handlers.done import handle_done
from apollo.handlers.tests._done_fixtures import _USER_ID, _old_path_patches, _problem
from apollo.ontology import KGGraph, build_node
from apollo.ontology.nodes import NodeType
from apollo.overseer.topic_score import TopicScoreResult
from apollo.stages.model import EXAM

pytestmark = pytest.mark.unit

_TOPIC = TopicScoreResult(80, "B", 0.8, 0.0, ())
_RUBRIC = {"overall": {"score": 0.5}}
_ADJUDICATOR = "compute_transcript_coverage_with_spans"


def _graph() -> KGGraph:
    """Two graded ideas and one definition, which no grade counts."""
    contents: list[tuple[NodeType, str, dict[str, str]]] = [
        ("equation", "eq1", {"symbolic": "P + q = c", "label": "Bernoulli"}),
        ("condition", "c1", {"applies_when": "steady flow", "label": ""}),
        ("definition", "d1", {"concept": "pressure", "meaning": "force per area"}),
    ]
    return KGGraph(
        nodes=[
            build_node(
                node_type=node_type,
                node_id=node_id,
                attempt_id=99,
                source="reference",
                content=content,
            )
            for node_type, node_id, content in contents
        ]
    )


def _verdict(*ids: str) -> tuple[dict[str, Any], dict[str, str]]:
    """One grader pass with a verdict for exactly ``ids``."""
    coverage = {
        "per_step": {i: "covered" for i in ids},
        "procedure_scores": {i: 1.0 for i in ids},
        "confidences": {i: 0.9 for i in ids},
        "negotiation_counts": {"dual": 0, "disputed": 0, "paraphrased": 0, "skipped": 0},
    }
    return coverage, {i: f"said {i}" for i in ids}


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
    problem = _problem()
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


@pytest.mark.parametrize("tables_ready", [False, True])
async def test_done_without_stage_passes_todays_exact_arguments(
    monkeypatch: pytest.MonkeyPatch, tables_ready: bool
) -> None:
    """Rule 2: the stage tables setting changes only the repeat lookup."""
    monkeypatch.delenv("APOLLO_STAGES_TABLES_READY", raising=False)
    if tables_ready:
        monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", "1")
    repeat_lookup: dict[str, Any] = {"exclude_exam": True} if tables_ready else {}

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
        call(
            db=done.db,
            user_id=_USER_ID,
            course_id=7,
            problem_id=42,
            exclude_attempt_id=99,
            **repeat_lookup,
        )
    ]
    assert done.mocks["compute_xp_earned"].call_args_list == [
        call(overall_score=80, difficulty="intro", is_reattempt=False)
    ]


async def test_exam_passes_none_for_asked_node_ids() -> None:
    done = await _run(overrides={_ADJUDICATOR: AsyncMock(return_value=_verdict())}, stage=EXAM)

    assert done.mocks["compute_topic_score"].call_args.kwargs["asked_node_ids"] is None


async def _refused_exam(overrides: dict[str, Any]) -> tuple[CoverageGradingError, dict[str, Any]]:
    """An Exam Done that must fail: the error, and proof that nothing was graded."""
    untouched: dict[str, Any] = {
        "_fence_grade_commit": AsyncMock(return_value=True),
        "apply_xp": AsyncMock(),
        "_release_grading_claim": AsyncMock(),
    }
    with pytest.raises(CoverageGradingError) as error:
        await _run(overrides={**untouched, **overrides}, graph=_graph(), stage=EXAM)
    untouched["_fence_grade_commit"].assert_not_awaited()
    untouched["apply_xp"].assert_not_awaited()
    untouched["_release_grading_claim"].assert_awaited_once()
    return error.value, untouched


async def test_exam_missing_verdict_retries_then_503() -> None:
    adjudicator = AsyncMock(side_effect=[_verdict("eq1"), _verdict("eq1")])

    error, _ = await _refused_exam({_ADJUDICATOR: adjudicator})

    assert adjudicator.await_count == 2
    assert error.stage == "exam_missing_verdict"


@pytest.mark.parametrize("listed", ["", "7"])
async def test_exam_second_pass_gets_the_same_arguments_with_reasoning_rule(
    monkeypatch: pytest.MonkeyPatch, listed: str
) -> None:
    monkeypatch.setenv("APOLLO_REASONING_GRADING_COURSE_IDS", listed)
    adjudicator = AsyncMock(side_effect=[_verdict("eq1"), _verdict("eq1", "c1")])
    rubric = MagicMock(return_value=_RUBRIC)

    await _run(
        overrides={_ADJUDICATOR: adjudicator, "compute_rubric": rubric},
        graph=_graph(),
        stage=EXAM,
    )

    first, second = adjudicator.await_args_list
    assert first.kwargs == second.kwargs
    assert ("reasoning_rule" in second.kwargs) is bool(listed)
    assert rubric.call_args.args[0] == _verdict("eq1", "c1")[0]


async def test_exam_second_pass_on_the_jev_judge(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APOLLO_NODE_JUDGE", "jev")
    jev = AsyncMock(side_effect=[_verdict("c1"), _verdict("eq1", "c1")])
    gpt = AsyncMock()

    done = await _run(
        overrides={"_jev_coverage": jev, _ADJUDICATOR: gpt}, graph=_graph(), stage=EXAM
    )

    first, second = jev.await_args_list
    assert first == second
    gpt.assert_not_awaited()
    assert set(done.out["coverage"]["procedure_scores"]) == {"eq1", "c1"}


async def test_exam_topic_score_failure_is_503() -> None:
    error, _ = await _refused_exam(
        {
            _ADJUDICATOR: AsyncMock(return_value=_verdict("eq1", "c1")),
            "compute_topic_score": MagicMock(side_effect=RuntimeError("secret internals")),
        }
    )

    assert error.stage == "exam_topic_score"
    assert "secret" not in error.last_error


async def test_exam_narrative_gets_exam_true() -> None:
    done = await _run(overrides={_ADJUDICATOR: AsyncMock(return_value=_verdict())}, stage=EXAM)

    assert done.mocks["generate_diagnostic"].call_args.kwargs["exam"] is True


async def test_exam_payload_and_report_carry_no_stage_marker() -> None:
    """The stored-grade replay and the recorded-bytes gates read both unchanged."""
    overrides = {_ADJUDICATOR: AsyncMock(return_value=_verdict("eq1", "c1"))}

    exam = await _run(overrides=overrides, graph=_graph(), stage=EXAM)
    teach = await _run(overrides=overrides, graph=_graph())

    assert exam.out == teach.out
    assert exam.attempt.diagnostic_report == teach.attempt.diagnostic_report


def _apply_xp(commits_so_far: list[int] | None = None) -> AsyncMock:
    """A progress write that can note how often Done had committed before it."""

    async def _award(*, db: MagicMock, **_kwargs: object) -> dict[str, int]:
        if commits_so_far is not None:
            commits_so_far.append(db.commit.await_count)
        return {"xp_before": 0, "xp_after": 10}

    return AsyncMock(side_effect=_award)


async def test_exam_uses_exam_xp_and_the_exam_repeat_rule() -> None:
    exam_xp = MagicMock(return_value=12)
    teach_xp = MagicMock()
    apply_xp = _apply_xp()

    done = await _run(
        overrides={
            _ADJUDICATOR: AsyncMock(return_value=_verdict()),
            "compute_exam_xp": exam_xp,
            "compute_xp_earned": teach_xp,
            "apply_xp": apply_xp,
        },
        stage=EXAM,
    )

    assert done.mocks["has_prior_graded_attempt"].await_args_list == [
        call(
            db=done.db,
            user_id=_USER_ID,
            course_id=7,
            problem_id=42,
            exclude_attempt_id=99,
            exam_only=True,
        )
    ]
    assert exam_xp.call_args_list == [
        call(overall_score=80, difficulty="intro", is_reattempt=False)
    ]
    teach_xp.assert_not_called()
    assert apply_xp.await_args_list == [
        call(db=done.db, user_id=_USER_ID, course_id=7, xp_delta=12)
    ]


@pytest.mark.parametrize(("stage", "expected"), [(EXAM, 0), (None, 1)])
async def test_exam_does_not_commit_before_apply_xp(stage: int | None, expected: int) -> None:
    """Rule 20: apply_xp's commit lands an Exam's grade; Teach Apollo commits first."""
    commits: list[int] = []

    await _run(
        overrides={
            _ADJUDICATOR: AsyncMock(return_value=_verdict()),
            "apply_xp": _apply_xp(commits),
        },
        stage=stage,
    )

    assert commits == [expected]


@pytest.mark.parametrize(("latch", "added"), [("1", {"exclude_exam": True}), ("", {})])
async def test_teach_done_excludes_exams_only_when_the_latch_is_on(
    monkeypatch: pytest.MonkeyPatch, latch: str, added: dict[str, bool]
) -> None:
    monkeypatch.setenv("APOLLO_STAGES_TABLES_READY", latch)

    done = await _run()

    assert done.mocks["has_prior_graded_attempt"].await_args_list == [
        call(
            db=done.db,
            user_id=_USER_ID,
            course_id=7,
            problem_id=42,
            exclude_attempt_id=99,
            **added,
        )
    ]
