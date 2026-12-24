"""The writer's reply: a strict schema, and code that owns every number it can count."""

from __future__ import annotations

import copy
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from pydantic import ValidationError

from apollo.schemas.problem import Problem
from apollo.stages.authoring.problem_draft import PROBLEM_DRAFT_SCHEMA, ProblemDraft, to_payload
from apollo.stages.script_eval import evaluate_script
from apollo.stages.script_schema import ProblemFacts

_FIXTURES = Path(__file__).parent / "fixtures"
_NUMERIC: dict[str, Any] = json.loads((_FIXTURES / "numeric_problem.json").read_text())
_CONCEPTUAL: dict[str, Any] = json.loads((_FIXTURES / "conceptual_problem.json").read_text())


def _payload(data: dict[str, Any]) -> dict[str, Any]:
    return to_payload(
        ProblemDraft.model_validate(data),
        code="stages_7",
        concept_slug="efflux",
        difficulty="standard",
    )


def _nodes(node: Any) -> Iterator[dict[str, Any]]:
    """Every schema node: the values of ``properties`` and ``$defs`` are nodes, their keys names."""
    yield node
    for key in ("properties", "$defs"):
        for child in node.get(key, {}).values():
            yield from _nodes(child)
    if "items" in node:
        yield from _nodes(node["items"])
    for branch in node.get("anyOf", []):
        yield from _nodes(branch)


def test_schema_is_strict_and_has_no_free_key_map() -> None:
    """OpenAI strict mode: every object lists all its keys and takes no other."""
    objects = 0
    for node in _nodes(PROBLEM_DRAFT_SCHEMA):
        assert not {"oneOf", "discriminator", "const"} & set(node)
        if node.get("type") != "object":
            continue
        objects += 1
        assert node["additionalProperties"] is False, node
        assert node["required"] == list(node["properties"]), node
    assert objects > 10


def test_payload_validates_as_a_problem_and_builds_a_graph() -> None:
    """A draft becomes the stored problem format for all six entry types."""
    payload = _payload(_NUMERIC)

    problem = Problem.model_validate(payload)
    graph = problem.to_kg_graph(attempt_id=1)

    assert {node.node_type for node in graph.nodes} == {
        "equation",
        "condition",
        "simplification",
        "definition",
        "variable_mapping",
        "procedure_step",
    }
    assert (payload["id"], payload["concept_id"], payload["difficulty"]) == (
        "stages_7",
        "efflux",
        "standard",
    )
    assert payload["given_values"] == {"g": 9.81, "h": 3.2, "A": 0.004}
    steps = {step["id"]: step["content"] for step in payload["reference_solution"]}
    assert steps["still_surface"]["substitution"] == {"P_hole": "P_top"}
    assert steps["find_flow"]["uses_equations"] == ["flow"]
    assert "script" not in payload
    # Gate 7 reads bound_variables off the top level of the payload.
    assert _payload(_CONCEPTUAL)["bound_variables"] == ["n"]


@settings(deadline=None, max_examples=40)
@given(st.permutations(_NUMERIC["reference_solution"]))
def test_order_and_step_numbers_come_from_code(steps: list[dict[str, Any]]) -> None:
    """The model cannot miscount: written order is the step number and the procedure order."""
    built = _payload(_NUMERIC | {"reference_solution": steps})["reference_solution"]

    assert [step["id"] for step in built] == [step["id"] for step in steps]
    assert [step["step"] for step in built] == list(range(1, len(steps) + 1))
    procedure = [
        step["content"]["order"] for step in built if step["entry_type"] == "procedure_step"
    ]
    assert procedure == [1, 2]


@pytest.mark.parametrize(
    ("field", "message"),
    [("reference_solution", "step ids"), ("given_values", "given symbols")],
)
def test_duplicate_step_id_or_given_is_rejected(field: str, message: str) -> None:
    """A repeated name would silently drop a given or a node from the graph."""
    draft = copy.deepcopy(_NUMERIC)
    draft[field].append(copy.deepcopy(draft[field][0]))

    with pytest.raises(ValidationError, match=message):
        ProblemDraft.model_validate(draft)


@pytest.mark.parametrize(
    ("data", "kind", "checked"),
    [(_NUMERIC, "numeric", 2), (_CONCEPTUAL, "conceptual", 0)],
    ids=["numeric", "conceptual"],
)
def test_fixture_scripts_pass_the_evaluator(data: dict[str, Any], kind: str, checked: int) -> None:
    """The two hand-written drafts are what later checks treat as passing."""
    facts = ProblemFacts.from_payload(_payload(data))

    evaluation = evaluate_script(ProblemDraft.model_validate(data).script, facts)

    assert evaluation.failures == ()
    assert evaluation.stored is not None
    assert evaluation.stored.kind == kind
    assert evaluation.stored.checks_summary.residual.checked == checked
