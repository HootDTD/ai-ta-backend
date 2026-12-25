"""Rule 8: nothing on the turn path can hand student text to SymPy or to authoring code."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

import apollo.stages.practice as practice

_REPO = Path(__file__).resolve().parents[4]
_PACKAGE = Path(practice.__file__).parent
_AUTHORING = ("script_writer", "script_eval", "script_store", "sympy_eval", "residual")
_BANNED = frozenset({"sympy", *_AUTHORING})
# stream.py needs the frame helpers of apollo/handlers/chat_stream.py, which loads
# SymPy through apollo.handlers.chat, and routes.py imports stream.py. Neither
# reads student text beyond passing it to turn.py.
_MAY_LOAD_SYMPY = frozenset({"stream", "routes"})


def _modules() -> list[str]:
    return sorted(path.stem for path in _PACKAGE.glob("*.py") if path.stem != "__init__")


def _imported_names(path: Path) -> set[str]:
    names: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            names.update(part for alias in node.names for part in alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            names.update((node.module or "").split("."))
            names.update(alias.name for alias in node.names)
    return names


def test_no_practice_file_imports_sympy_or_authoring_code() -> None:
    for path in _PACKAGE.glob("*.py"):
        assert not _imported_names(path) & _BANNED, path.name


def test_student_text_never_reaches_sympy() -> None:
    banned = ["sympy", *(f"apollo.stages.{name}" for name in _AUTHORING)]
    checked = [name for name in _modules() if name not in _MAY_LOAD_SYMPY]
    running = {
        name: subprocess.Popen(
            [
                sys.executable,
                "-c",
                f"import sys, apollo.stages.practice.{name}\n"
                f"print(*[m for m in {banned!r} if m in sys.modules])",
            ],
            cwd=_REPO,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for name in checked
    }

    assert {"engine", "tutor", "citations", "leak_checks", "turn_store", "turn"} <= set(checked)
    for name, process in running.items():
        out, err = process.communicate(timeout=120)
        assert process.returncode == 0, f"{name}: {err}"
        assert not out.strip(), f"{name} loads {out}"
