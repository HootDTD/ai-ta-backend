"""Rule 12, the free checks: format, numbers and near-copy (contracts 8)."""

from __future__ import annotations

import copy
import itertools
import json
import logging
from pathlib import Path
from typing import Any

import pytest

from apollo.provisioning.problem_hash import problem_dup_hash
from apollo.provisioning.promotion_lint import content_active_gates, run_promotion_lint
from apollo.schemas.problem import Problem
from apollo.stages.authoring.checks import (
    CheckFailure,
    FormattedProblem,
    check_format,
    check_near_copy,
    check_numbers,
)
from apollo.stages.authoring.writer import ConceptBrief, ExistingProblem
from apollo.stages.script_schema import StoredScript
from apollo.stages.tests.source_scan import REPO

_FIXTURES = Path(__file__).parent / "fixtures"


def fixture_draft(name: str) -> dict[str, Any]:
    found: dict[str, Any] = json.loads((_FIXTURES / f"{name}_problem.json").read_text())
    return found


def brief(*existing: ExistingProblem) -> ConceptBrief:
    return ConceptBrief(
        course_name="Course",
        subject_name="Subject",
        concept_slug="efflux",
        concept_name="Efflux",
        description="",
        canonical_symbols=("v", "h", "g", "A", "Q", "P"),
        symbol_meanings={},
        normalization_map={},
        examples=(),
        existing=existing,
    )


def formatted(data: dict[str, Any], *existing: ExistingProblem) -> FormattedProblem:
    result = check_format(data, brief(*existing), code="gen_1", difficulty="intro")
    assert isinstance(result, FormattedProblem), result
    return result


def _numbers(data: dict[str, Any]) -> StoredScript | CheckFailure:
    checked = formatted(data)
    return check_numbers(checked.draft, checked.facts)


def _failure(result: object) -> tuple[str, bool]:
    assert isinstance(result, CheckFailure), result
    return result.check, result.repairable


def _existing(data: dict[str, Any]) -> ExistingProblem:
    problem = Problem.model_validate(formatted(data).payload)
    return ExistingProblem(problem.problem_text, problem_dup_hash(problem))


def _equation(data: dict[str, Any], step_id: str) -> dict[str, Any]:
    found: dict[str, Any] = next(
        s["content"] for s in data["reference_solution"] if s["id"] == step_id
    )
    return found


def test_format_returns_the_annotated_payload_and_its_facts() -> None:
    """What the later checks and the insert read is exactly what the lint passed."""
    result = formatted(fixture_draft("numeric"))

    assert result.payload["id"] == "gen_1"
    assert result.payload["reference_solution"][0]["entity_key"].endswith(".frictionless")
    assert result.payload["declared_paths"]
    assert result.facts.problem_text == result.payload["problem_text"]


def test_schema_error_and_lint_gate_failure_are_repairable(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A format failure gets the one repair; its reason and log line quote no problem text."""
    extra = fixture_draft("numeric") | {"surprise": 1}
    broken = fixture_draft("numeric")
    _equation(broken, "energy")["symbolic"] = "g*h = = v**2/2"
    unresolved = fixture_draft("numeric")
    unresolved["reference_solution"][-1]["content"]["uses_equations"] = ["frictionless"]

    with caplog.at_level(logging.INFO, logger="apollo.stages.authoring.checks"):
        for data in (extra, broken, unresolved):
            result = check_format(data, brief(), code="gen_1", difficulty="intro")
            assert _failure(result) == ("format", True)
            assert isinstance(result, CheckFailure)
            assert "wide open tank" not in result.reason

    assert caplog.text.count("check=format result=fail") == 3
    assert "wide open tank" not in caplog.text


def test_gate_nine_is_not_run() -> None:
    """Gate 9 wrongly refutes right answers; the residual check replaces it (contracts 6.1)."""
    data = fixture_draft("numeric")
    data["reference_solution"].insert(
        -1,
        {
            "entry_type": "equation",
            "id": "stated_answer",
            "depends_on": [],
            "content": {"symbolic": "Q = 0.5", "label": "stated answer", "display": False},
        },
    )

    payload = formatted(data).payload

    refused = run_promotion_lint(
        payload,
        canonical_symbols=set(brief().canonical_symbols),
        normalization_map={},
        existing_problem_hashes=set(),
        active_gates=content_active_gates(payload),
    )
    assert refused.failed_gate == 9


def test_exact_duplicate_is_a_near_copy_and_not_repairable() -> None:
    existing = _existing(fixture_draft("numeric"))

    result = check_format(
        fixture_draft("numeric"), brief(existing), code="gen_2", difficulty="intro"
    )

    assert _failure(result) == ("near_copy", False)
    assert _failure(check_near_copy(existing.problem_text, brief(existing))) == ("near_copy", False)


def test_renumbered_copy_is_caught() -> None:
    existing = _existing(fixture_draft("numeric"))
    renumbered = existing.problem_text.replace("3.2 m", "5.75 m").replace("0.0040", "0.011")

    assert renumbered != existing.problem_text
    result = check_near_copy(f"  {renumbered.upper()} ", brief(existing))

    assert _failure(result) == ("near_copy", False)


@pytest.mark.parametrize(
    ("written", "retyped"),
    [("m^2", "m\u00b2"), ("g = 9.81", "g=9.81"), ("m/s^2", "m / s\u00b2")],
)
def test_retyping_a_formula_does_not_hide_a_copy(written: str, retyped: str) -> None:
    existing = _existing(fixture_draft("numeric"))
    assert written in existing.problem_text
    copied = existing.problem_text.replace(written, retyped)

    assert _failure(check_near_copy(copied, brief(existing))) == ("near_copy", False)


def test_different_series_with_the_same_wording_is_not_a_copy() -> None:
    """Text similarity alone would reject most new calculus problems."""
    wording = (
        "Use a comparison test to determine whether sum_{n=1}^infinity %s converges or diverges."
    )
    existing = ExistingProblem(wording % "1/(n^2 + 1)", "h")

    assert check_near_copy(wording % "n/(n^3 + 1)", brief(existing)) is None


def test_near_copy_flags_only_the_known_packaged_pair() -> None:
    groups: dict[str, list[tuple[str, str]]] = {}
    for path in sorted(REPO.glob("apollo/subjects/*/concepts/*/problems/*.json")):
        text = json.loads(path.read_text())["problem_text"]
        groups.setdefault(path.parents[1].name, []).append((path.stem, text))

    pairs = [
        (concept, first, second)
        for concept, problems in groups.items()
        for first, second in itertools.combinations(problems, 2)
    ]
    flagged = [
        (concept, first[0], second[0])
        for concept, first, second in pairs
        if check_near_copy(second[1], brief(ExistingProblem(first[1], "h"))) is not None
    ]

    assert len(pairs) == 164
    assert flagged == [("numerical_integration", "problem_01", "problem_02")]


def test_wrong_claimed_value_is_not_repairable() -> None:
    """A repair call would only fit the number to the check."""
    data = fixture_draft("numeric")
    data["script"]["steps"][0]["checks"][0]["claimed_value"] = "5.000"

    assert _failure(_numbers(data)) == ("numbers", False)


def test_a_script_format_failure_is_repairable() -> None:
    data = fixture_draft("numeric")
    data["script"]["steps"][0]["name"] = "Speed at section 2"

    assert _failure(_numbers(data)) == ("format", True)


def test_numeric_problem_without_a_checked_equation_fails() -> None:
    data = fixture_draft("numeric")
    for step_id in ("energy", "flow"):
        _equation(data, step_id)["display"] = True

    assert _failure(_numbers(data)) == ("numbers", False)


def prose_target_draft() -> dict[str, Any]:
    """The numeric fixture asked for in words, which makes its script conceptual."""
    data = fixture_draft("numeric")
    data["target_unknown"] = "whether the tank drains quickly"
    data["script"]["answer"] = {"symbol": None, "unit": None}
    data["reference_solution"] = [
        s for s in data["reference_solution"] if s["entry_type"] != "variable_mapping"
    ]
    data["reference_solution"][-1]["depends_on"] = ["find_speed", "flow"]
    data["script"]["steps"][1]["covers"] = ["flow", "find_flow"]
    return data


def test_conceptual_problem_with_numbers_still_needs_a_checked_equation() -> None:
    """Calling a problem conceptual must not skip the equation check."""
    data = prose_target_draft()
    checked = _numbers(data)
    assert isinstance(checked, StoredScript) and checked.kind == "conceptual"

    for step_id in ("energy", "flow"):
        _equation(data, step_id)["display"] = True

    assert _failure(_numbers(data)) == ("numbers", False)


def test_material_input_is_rejected() -> None:
    """The blind solver sees only the text, so a value from a table can never be confirmed."""
    data = fixture_draft("numeric")
    value = copy.deepcopy(data["script"]["steps"][0]["inputs"][0])
    value["source"] = {"kind": "material", "doc_id": 3, "locator": None, "note": "a table"}
    value["value"] = "9.81"
    data["script"]["steps"][0]["inputs"][0] = value

    assert _failure(_numbers(data)) == ("format", True)


def _with_text(where: tuple[str | int, ...], text: str) -> dict[str, Any]:
    data = fixture_draft("conceptual")
    target: Any = data
    for key in where[:-1]:
        target = target[key]
    target[where[-1]] = f"{target[where[-1]]} {text}"
    return data


_LAST = ("script", "steps", 1)


@pytest.mark.parametrize(
    "where",
    [
        ("problem_text",),
        ("script", "route"),
        (*_LAST, "name"),
        (*_LAST, "instruction"),
        (*_LAST, "why"),
        (*_LAST, "usual_mistake"),
        (*_LAST, "hints", "nudge"),
        (*_LAST, "checks", 0, "expected_text"),
        (*_LAST, "checks", 0, "accept", 1, "text"),
    ],
)
def test_a_link_in_the_problem_or_any_script_text_fails_the_format_check(
    where: tuple[str | int, ...],
) -> None:
    """Hoot shows this text as Markdown: a link or an image in it would be live."""
    result = check_format(
        _with_text(where, "See [the notes](https://example.test/a)."),
        brief(),
        code="gen_1",
        difficulty="intro",
    )

    assert isinstance(result, CheckFailure), result
    assert _failure(result) == ("format", True)
    assert ".".join(map(str, where)) in result.reason
    assert "example.test" not in result.reason


@pytest.mark.parametrize(
    "text",
    [
        "Read http://example.test/a first.",
        "Read HTTPS://example.test first.",
        "Read www.example.test first.",
        "![chart](https://example.test/c.png)",
        "![chart](c.png)",
        "[notes](/courses/1)",
        "[notes](example.test/a)",
        "[notes](mailto:a@example.test)",
        "[notes](javascript:alert(1))",
        "\n[1]: https://example.test/a",
        "<img src=x.png>",
        '<a href="x">here</a>',
        "<br/>",
        "<!-- aside -->",
        "<script>alert(1)</script>",
    ],
)
def test_links_images_and_html_are_rejected(text: str) -> None:
    result = check_format(
        _with_text((*_LAST, "usual_mistake"), text), brief(), code="gen_1", difficulty="intro"
    )

    assert _failure(result) == ("format", True)


@pytest.mark.parametrize(
    "text",
    [
        "Here x < 3 and y > 2.",
        "Here x<3 and 0<y<=1.",
        "The mean $\\langle v \\rangle$ is what matters.",
        "Note that a<b and c>d.",
        "Take $p<q$, then $q>r$.",
        "The interval [0, 1] (closed) and E[X](1-p).",
        "Data: the series is positive.",
    ],
)
def test_maths_with_angle_brackets_or_brackets_is_not_markup(text: str) -> None:
    formatted(_with_text((*_LAST, "usual_mistake"), text))
