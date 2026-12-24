"""What the step-script modules may import, and who may import them."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from apollo.stages.tests.source_scan import REPO, scanned_files

# SymPy, model calls of up to 300 s and database writes: authoring time only.
_AUTHORING = tuple(
    f"apollo.stages.{name}"
    for name in ("sympy_eval", "residual", "script_eval", "script_writer", "script_store")
)
_SCRIPT_MODULES = (
    "units",
    "numparse",
    "rounding",
    "exprread",
    "safe_expr",
    "worked_line",
    "sympy_eval",
    "script_schema",
    "numeric_verdict",
    "residual",
    "diagnostics",
    "script_eval",
    "script_writer",
    "script_store",
)
_PROVISIONING = "apollo.provisioning"
_OLD_GENERATOR = "apollo.provisioning.problem_generation"


def _imports(source: str, path: str) -> set[str]:
    """Every dotted name ``source`` imports directly, ``from`` names included."""
    package = Path(path).parent.parts
    found: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else ()
            module = ".".join([*base, *([node.module] if node.module else [])])
            found.add(module)
            found.update(f"{module}.{alias.name}" for alias in node.names)
    return found


def _under(source: str, path: str, banned: tuple[str, ...]) -> list[str]:
    return sorted(
        name
        for name in _imports(source, path)
        if any(name == root or name.startswith(f"{root}.") for root in banned)
    )


def _violations(paths: list[Path], banned: tuple[str, ...]) -> dict[str, list[str]]:
    assert paths
    return {
        relative: found
        for path in paths
        for relative in [path.relative_to(REPO).as_posix()]
        if (found := _under(path.read_text(), relative, banned))
    }


def test_request_path_never_imports_authoring_modules() -> None:
    request_path = [
        *scanned_files("apollo/handlers/**/*.py"),
        *scanned_files("apollo/hoot_bridge/**/*.py"),
        REPO / "apollo/api.py",
    ]
    assert _violations(request_path, _AUTHORING) == {}


def test_script_modules_never_import_provisioning() -> None:
    files = [REPO / f"apollo/stages/{name}.py" for name in _SCRIPT_MODULES]
    assert _violations(files, (_PROVISIONING,)) == {}


def test_stage_code_never_imports_the_old_problem_generator() -> None:
    """The owner's rule: stage problems are never made by the existing generator."""
    assert _violations(scanned_files("apollo/stages/**/*.py"), (_OLD_GENERATOR,)) == {}


@pytest.mark.parametrize(
    "source",
    [
        "import apollo.stages.residual",
        "from apollo.stages import residual",
        "from apollo.stages.residual import check_residuals",
        "from ..stages import residual",
        "def f():\n    from apollo.stages.residual import check_residuals",
    ],
)
def test_every_import_form_is_seen(source: str) -> None:
    assert _under(source, "apollo/handlers/next.py", _AUTHORING)


def test_authoring_may_use_provisioning_but_a_script_module_may_not() -> None:
    """The contracts' authoring checks call the promotion lint; only the generator is banned."""
    source = "from apollo.provisioning.promotion_lint import run_promotion_lint"

    assert _under(source, "apollo/stages/authoring/checks.py", (_OLD_GENERATOR,)) == []
    assert _under(source, "apollo/stages/script_eval.py", (_PROVISIONING,))
