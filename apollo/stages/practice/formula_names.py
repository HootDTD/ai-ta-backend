"""A step's formula names, matched as whole words.

Pure: the turn path imports it, and so does the authoring check in
``script_eval``, which loads SymPy and so cannot be imported by the turn path.
"""

from __future__ import annotations

import re

from apollo.stages.script_schema import StoredScript, StoredStep

_APOSTROPHES = str.maketrans("‘’ʼ′", "''''")


def formula_names(step: StoredStep) -> tuple[str, ...]:
    """The step's formula name and aliases, blanks left out."""
    return tuple(name for name in (step.formula.name, *step.formula.aliases) if name.strip())


def mentions(text: str, phrase: str) -> bool:
    """Whether ``phrase`` appears in ``text`` as whole words, in any case."""
    haystack, needle = (
        " ".join(part.translate(_APOSTROPHES).casefold().split()) for part in (text, phrase)
    )
    return bool(needle) and re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def safe_step_names(script: StoredScript) -> list[str]:
    """The names to list up front.

    The authoring check holds a step's name only to its own formula, so a name
    that gives away another step's formula becomes "Step N" here.
    """
    others = [
        [
            name
            for other, step in enumerate(script.steps)
            if other != own
            for name in formula_names(step)
        ]
        for own in range(len(script.steps))
    ]
    return [
        f"Step {position + 1}"
        if any(mentions(step.name, name) for name in others[position])
        else step.name
        for position, step in enumerate(script.steps)
    ]
