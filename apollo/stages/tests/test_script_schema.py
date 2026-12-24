"""The step-script contract (6.1): what a model may write and what code stores."""

from __future__ import annotations

import copy
import json
from collections.abc import Callable, Iterator, Mapping
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import ValidationError

from apollo.agent.structured_llm import call_structured
from apollo.persistence.models import Problem
from apollo.stages.script_schema import (
    SCRIPT_DRAFT_SCHEMA,
    ProblemFacts,
    ScriptDraft,
    StoredScript,
    derived_names,
    evaluation_inputs,
    script_sha,
)

_REPO = Path(__file__).resolve().parents[3]
_FIXTURES = sorted((Path(__file__).parent / "fixtures" / "scripts").glob("*.json"))


def _fixture(name: str) -> dict[str, Any]:
    path = Path(__file__).parent / "fixtures" / "scripts" / f"{name}.json"
    document: dict[str, Any] = json.loads(path.read_text())
    return document


def _draft(name: str = "calc_trapezoid_04") -> dict[str, Any]:
    draft: dict[str, Any] = _fixture(name)["draft"]
    return draft


def _stored(draft: dict[str, Any]) -> dict[str, Any]:
    """The draft with every code-owned field filled with a placeholder."""
    stored = copy.deepcopy(draft)
    stored["kind"] = "numeric"
    stored["checks_summary"] = {"residual": {"checked": 1, "not_checkable": 0}}
    for step in stored["steps"]:
        step["formula"]["display"] = "x"
        for index, item in enumerate(step["inputs"]):
            item["value"] = f"{index + 1}.5"
            item["verified"] = True
        for check in step["checks"]:
            if check["type"] == "numeric":
                check |= {
                    "expected_value": "0.25",
                    "expected_exact": "1/4",
                    "tol_abs": "0",
                    "worked_line": "x",
                    "diagnostics": [{"category": "sign", "part": "x", "value": "-0.25"}],
                    "leak_check": "strict",
                }
            elif check["type"] == "symbolic":
                check |= {"samples": [{"x": "0.5", "value": "1"}], "worked_line": "x"}
    return stored


def _nodes(schema: Mapping[str, Any]) -> Iterator[Mapping[str, Any]]:
    """Every schema node; the keys of ``properties`` and ``$defs`` are names, not keywords."""
    yield schema
    children = [*schema.get("properties", {}).values(), *schema.get("$defs", {}).values()]
    children += schema.get("anyOf", [])
    if "items" in schema:
        children.append(schema["items"])
    for child in children:
        yield from _nodes(child)


def _ask(reply: dict[str, Any]) -> dict[str, Any]:
    """Run ``reply`` through the validator that checks every real model answer."""
    choice = SimpleNamespace(
        message=SimpleNamespace(content=json.dumps(reply), refusal=None), finish_reason="stop"
    )
    response = SimpleNamespace(choices=[choice], usage=None)
    client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=lambda **_: response))
    )
    return call_structured(
        purpose="script_writer",
        system="s",
        payload={},
        schema_name="script_draft",
        schema=SCRIPT_DRAFT_SCHEMA,
        client=client,
    ).data


def test_strict_schema_has_no_unsupported_keyword() -> None:
    """OpenAI strict mode rejects the request unless every object is closed and complete."""
    banned = {
        "oneOf",
        "discriminator",
        "default",
        "title",
        "const",
        "minLength",
        "maxLength",
        "pattern",
        "minItems",
        "maxItems",
    }
    objects = 0
    for node in _nodes(SCRIPT_DRAFT_SCHEMA):
        assert not banned & set(node), node
        if "properties" in node:
            objects += 1
            assert node["additionalProperties"] is False
            assert node["required"] == list(node["properties"])
    assert objects > 8


def test_draft_has_no_code_owned_field() -> None:
    """Rule 9 and 10: the model cannot state an expected value, a tolerance or the kind."""
    names = {name for node in _nodes(SCRIPT_DRAFT_SCHEMA) for name in node.get("properties", {})}
    assert not names & {
        "expected_value",
        "expected_exact",
        "tol_abs",
        "tolerance",
        "version",
        "carry_sig_figs",
        "checks_summary",
        "worked_line",
        "diagnostics",
        "leak_check",
        "samples",
        "display",
        "verified",
    }
    assert set(SCRIPT_DRAFT_SCHEMA["properties"]) == {"route", "constants", "answer", "steps"}


@pytest.mark.parametrize("path", _FIXTURES, ids=lambda path: path.stem)
def test_fixture_drafts_validate_and_pass_the_strict_schema(path: Path) -> None:
    """The hand-written scripts are what a model is asked to return, field for field."""
    assert len(_FIXTURES) == 5
    document = json.loads(path.read_text())
    assert (_REPO / document["problem_file"]).is_file()
    reply = _ask(document["draft"])
    assert ScriptDraft.model_validate(reply).model_dump(mode="json") == document["draft"]


def _set(path: tuple[str | int, ...], value: Any) -> Callable[[dict[str, Any]], None]:
    def change(draft: dict[str, Any]) -> None:
        target: Any = draft
        for part in path[:-1]:
            target = target[part]
        target[path[-1]] = value

    return change


@pytest.mark.parametrize(
    "change",
    [
        _set(("steps", 0, "checks", 0, "type"), "guess"),
        _set(("steps", 0, "checks", 0, "expected_value"), "1"),
        _set(("carry_sig_figs",), 1),
        _set(("steps", 0, "formula", "display"), "x"),
    ],
    ids=["check type", "expected value", "carry figures", "display"],
)
def test_unknown_check_type_and_extra_key_are_rejected(
    change: Callable[[dict[str, Any]], None],
) -> None:
    """A code-owned field smuggled into a draft is an error, never silently kept."""
    draft = _draft()
    change(draft)
    with pytest.raises(ValidationError):
        ScriptDraft.model_validate(draft)


_STEP = _draft()["steps"][0]
_PART = {"id": "a1", "text": "t"}
_SYMBOLIC_DOMAIN = ("steps", 3, "checks", 0, "domain")


@pytest.mark.parametrize(
    ("name", "path", "value"),
    [
        ("calc_trapezoid_04", ("steps",), []),
        ("calc_trapezoid_04", ("steps",), [_STEP] * 13),
        ("calc_trapezoid_04", ("steps", 0, "checks"), []),
        ("calc_trapezoid_04", ("steps", 0, "checks"), [_STEP["checks"][0]] * 9),
        ("calc_trapezoid_04", ("steps", 2, "checks", 0, "accept"), []),
        (
            "calc_trapezoid_04",
            ("steps", 2, "checks", 0, "accept"),
            [{"id": f"a{n}", "text": "t"} for n in range(7)],
        ),
        ("calc_trapezoid_04", ("steps", 2, "checks", 0, "accept"), [_PART, _PART]),
        ("calc_trapezoid_04", ("route",), "r" * 601),
        ("calc_trapezoid_04", ("steps", 0, "name"), ""),
        ("calc_trapezoid_04", ("steps", 0, "checks", 0, "expression"), "a" * 401),
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, []),  # what the first live probe returned
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, [1.0]),
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, [1.0, 2.0, 3.0]),
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, [2.0, 2.0]),
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, [3.0, 1.0]),
        ("calc_ibp_01", _SYMBOLIC_DOMAIN, [0.0, float("inf")]),
    ],
)
def test_domain_and_size_limits(name: str, path: tuple[str | int, ...], value: Any) -> None:
    """The limits the strict schema cannot carry are still enforced after the call."""
    draft = _draft(name)
    ScriptDraft.model_validate(draft)
    _set(path, value)(draft)
    with pytest.raises(ValidationError):
        ScriptDraft.model_validate(draft)


def test_script_sha_is_stable_and_order_independent() -> None:
    """A JSONB round trip reorders keys; that must not look like a changed script (409)."""
    stored = StoredScript.model_validate(_stored(_draft()))
    reordered = json.loads(json.dumps(stored.model_dump(mode="json"), sort_keys=True))
    assert script_sha(StoredScript.model_validate(reordered)) == script_sha(stored)
    assert len(script_sha(stored)) == 64
    assert stored.version == 1
    assert stored.carry_sig_figs == 3

    changed = copy.deepcopy(reordered)
    changed["steps"][0]["checks"][0]["expected_value"] = "0.26"
    assert script_sha(StoredScript.model_validate(changed)) != script_sha(stored)


def test_problem_facts_from_row_and_payload_agree() -> None:
    """A problem evaluated before it is inserted reads the same as the stored row."""
    payload = json.loads((_REPO / _fixture("calc_trapezoid_04")["problem_file"]).read_text())
    row = Problem.from_pydantic_payload(payload, course_id=1, concept_id=2)
    facts = ProblemFacts.from_row(row)

    assert ProblemFacts.from_payload(payload) == facts
    assert facts.problem_text == payload["problem_text"]
    assert facts.given_values == {"a": 1.0, "b": 2.0, "n": 4.0}
    assert facts.target_unknown == "T"
    assert [step["id"] for step in facts.steps] == [s["id"] for s in payload["reference_solution"]]

    # Plain data: nothing reaches back into the row, which a rollback expires.
    facts.steps[0]["content"]["symbolic"] = "changed"
    facts.given_values["a"] = 9.0
    assert row.reference_solution["steps"][0]["content"]["symbolic"] != "changed"
    assert row.given_values["a"] == 1.0


def test_derived_names_and_inputs_include_earlier_results_of_the_same_step() -> None:
    """Rule 10: whatever the student had to work out may arrive rounded; givens may not."""
    draft = _draft()
    step = draft["steps"][1]
    step["inputs"].append(
        {
            "symbol": "k",
            "latex": "k",
            "unit": None,
            "source": {"kind": "constant", "doc_id": None, "locator": None, "note": ""},
            "value": None,
        }
    )
    stored = StoredScript.model_validate(_stored(draft)).steps[1]

    for either in (ScriptDraft.model_validate(draft).steps[1], stored):
        assert derived_names(either, 0) == {"h"}
        assert derived_names(either, 2) == {"h", "f0", "f1"}

    assert evaluation_inputs(stored, 0) == {
        "a": Decimal("1.5"),
        "h": Decimal("2.5"),
        "b": Decimal("3.5"),
        "k": Decimal("4.5"),
    }
    assert evaluation_inputs(stored, 2) == evaluation_inputs(stored, 0) | {
        "f0": Decimal("0.25"),
        "f1": Decimal("0.25"),
    }


def test_derived_names_and_inputs_skip_idea_checks() -> None:
    """An idea check produces no value, so it adds nothing for later checks."""
    draft = _draft()
    step = draft["steps"][1]
    step["checks"].insert(0, draft["steps"][2]["checks"][0])
    stored = StoredScript.model_validate(_stored(draft)).steps[1]

    assert derived_names(stored, 2) == {"h", "f0"}
    assert set(evaluation_inputs(stored, 2)) == {"a", "b", "h", "f0"}
