"""Rule 24: no added call uses a model above the ceiling or one with a shutdown date."""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import Literal

import pytest

from config import models

_REPO = Path(__file__).resolve().parents[3]
_LEAK_ADAPTER = "apollo/stages/authoring/checks.py"

_MODEL_NAME = re.compile(r"gpt-|text-embedding-|claude-|gemini-|^o[134](-.*)?$", re.IGNORECASE)
_BANNED_HELPERS = frozenset(
    {
        "answer_reference_question",
        "check_question_relevance",
        "extract_and_filter_keywords",
        "parse_question",
        "_score_and_answer_snippet",  # the citation scorer
        "cheap_chat",
        "main_chat",
        "solve_with_bundle",
        "solve_with_bundle_stream",
        "MeteredChat",
        "_is_reasoning_model",
        "format_answer",
        "check_problem_leak",
        "MODEL_PRICES",
        "cost_usd_for",
    }
)

Target = Literal["stages", "replay"]


def _docstrings(tree: ast.Module) -> set[int]:
    owners = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    return {
        id(node.body[0].value)
        for node in ast.walk(tree)
        if isinstance(node, owners) and node.body and isinstance(node.body[0], ast.Expr)
    }


def _identifiers(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Name):
        return [node.id]
    if isinstance(node, ast.Attribute):
        return [node.attr]
    if isinstance(node, ast.alias):
        return [node.name.rsplit(".", 1)[-1]]
    return []


def _imported_modules(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [alias.name for alias in node.names]
    if isinstance(node, ast.ImportFrom) and node.module:
        return [node.module]
    return []


def _pin_violations(source: str, target: Target, path: str = "") -> list[str]:
    """What ``source`` does that rule 24 forbids for its kind of file.

    The replay calls the real adjudicator, which pins ``MAIN_MODEL``, so only
    literal model names and banned helpers apply to it.
    """
    banned = _BANNED_HELPERS
    if target == "stages":
        banned = banned | {"MAIN_MODEL"}
    if path == _LEAK_ADAPTER:
        banned = banned - {"check_problem_leak"}

    tree = ast.parse(source)
    docstrings = _docstrings(tree)
    found: list[str] = []
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in docstrings
            and _MODEL_NAME.search(node.value)
        ):
            found.append(f"model literal {node.value!r}")
        found += [f"banned {name}" for name in _identifiers(node) if name in banned]
        if target == "stages":
            found += [
                f"import of {module}"
                for module in _imported_modules(node)
                if module.split(".")[0] == "openai"
            ]
    return found


def _scanned_files(pattern: str) -> list[Path]:
    return [
        path
        for path in _REPO.glob(pattern)
        if "tests" not in path.relative_to(_REPO).parts
        and not path.name.startswith("test_")
        and path.name != "conftest.py"
    ]


def test_stage_calls_within_ceiling() -> None:
    assert set(models.STAGE_CALLS) == {
        "tutor_writer",
        "tutor_judge",
        "script_writer",
        "problem_writer",
        "cold_solve",
        "idea_compare",
        "leak_judge",
    }
    for purpose, (model, effort, max_tokens, timeout_s) in models.STAGE_CALLS.items():
        assert (model, effort) in models.STAGE_CALL_CEILING, purpose
        assert model in models.STAGE_MODEL_PRICES_USD_PER_MTOK, purpose
        assert max_tokens > 0 and timeout_s > 0, purpose


def test_stage_code_uses_no_model_literal_or_banned_helper() -> None:
    stage_files = _scanned_files("apollo/stages/**/*.py")
    assert stage_files
    targets: list[tuple[Target, list[Path]]] = [
        ("stages", stage_files),
        # Module F1's replay. No match passes, because F1 may merge later.
        ("replay", _scanned_files("campaign/reasoning_replay*.py")),
    ]
    found = [
        f"{relative}: {violation}"
        for target, paths in targets
        for path in paths
        for relative in [path.relative_to(_REPO).as_posix()]
        for violation in _pin_violations(path.read_text(), target, relative)
    ]
    assert found == []


@pytest.mark.parametrize("target", ["stages", "replay"])
@pytest.mark.parametrize(
    "source",
    [
        'MODEL = "gpt-6.2-sol"',
        'def f(x):\n    return call(model=f"gpt-{x}")',
        'MODEL = "text-embedding-3-large"',
        'MODEL = "claude-x"',
        'MODEL = "gemini-x"',
        'MODEL = "o1"',
        'MODEL = "o3-mini"',
        "from apollo.agent._llm import cheap_chat",
        "import ai.main_ai\nai.main_ai.solve_with_bundle()",
        "from x import format_answer as render",
        "cost = cost_usd_for(model)",
        "from apollo.provisioning.metered_chat import MeteredChat",
        "from apollo.provisioning.problem_leak_guard import check_problem_leak",
    ],
)
def test_ast_rules_catch_each_violation(source: str, target: Target) -> None:
    assert _pin_violations(source, target)


@pytest.mark.parametrize(
    "source",
    [
        "from config.models import MAIN_MODEL",
        "from config import models\nmodels.MAIN_MODEL",
        "import openai",
        "from openai import OpenAI",
    ],
)
def test_main_model_and_openai_are_banned_in_stage_code_but_not_in_the_replay(source: str) -> None:
    assert _pin_violations(source, "stages")
    assert _pin_violations(source, "replay") == []


def test_ast_rules_pass_what_the_contract_allows() -> None:
    source = (
        '"""Docstrings may name gpt-5.1."""\n'
        'ROWS = ("o2", "solo1", "STAGE_MODEL_PRICES_USD_PER_MTOK")\n'
        "def f():\n"
        '    """gpt-4o is banned."""\n'
    )
    assert _pin_violations(source, "stages") == []


def test_leak_guard_is_allowed_only_in_the_authoring_adapter() -> None:
    source = "from apollo.provisioning.problem_leak_guard import check_problem_leak"
    assert _pin_violations(source, "stages", _LEAK_ADAPTER) == []
    assert _pin_violations(source, "stages", "apollo/stages/practice/tutor.py")
