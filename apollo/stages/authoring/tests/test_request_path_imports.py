"""Rule 14: what a student request imports cannot write or check a problem."""

from __future__ import annotations

import ast
from pathlib import Path

from apollo.stages.tests.source_scan import REPO

_ROOT = "apollo.stages.topup_hook"
_REQUEST_SAFE = {
    "apollo.stages.authoring",
    "apollo.stages.authoring.jobs",
    "apollo.stages.authoring.topup",
}
_BANNED = ("sympy", "openai", "apollo.agent", "apollo.provisioning")


def _source(module: str) -> Path | None:
    base = REPO.joinpath(*module.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


def _imported(module: str, path: Path) -> set[str]:
    """Every dotted name the file imports, ``from`` names included."""
    parts = module.split(".")
    package = parts if path.name == "__init__.py" else parts[:-1]
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = package[: len(package) - node.level + 1] if node.level else []
            source = ".".join([*base, *([node.module] if node.module else [])])
            found.add(source)
            found.update(f"{source}.{alias.name}" for alias in node.names)
    return found


def _walk(root: str) -> tuple[set[str], set[str]]:
    """The stage modules ``root`` reaches, and everything they import."""
    reached: set[str] = set()
    imported: set[str] = set()
    pending = [root]
    while pending:
        module = pending.pop()
        path = _source(module)
        if module in reached or path is None:
            continue
        reached.add(module)
        # Importing a module runs the packages above it.
        names = _imported(module, path) | {module.rpartition(".")[0]}
        imported |= names
        pending.extend(name for name in names if name.startswith("apollo.stages"))
    return reached, imported


def test_request_path_modules_never_reach_authoring_code() -> None:
    reached, imported = _walk(_ROOT)

    assert {name for name in reached if name.startswith("apollo.stages.authoring")} == _REQUEST_SAFE
    assert [
        name
        for name in sorted(imported)
        if any(name == banned or name.startswith(f"{banned}.") for banned in _BANNED)
    ] == []
