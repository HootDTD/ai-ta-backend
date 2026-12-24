"""Rule 6: a formula name is matched as whole words, however the student punctuates it."""

from __future__ import annotations

import pytest

from apollo.stages.practice.formula_names import formula_names, mentions, safe_step_names
from apollo.stages.practice.tests import _builders as build


@pytest.mark.parametrize(
    "text, phrase, found",
    [
        ("I'd use Bernoulli here", "bernoulli", True),
        ("BERNOULLI’S   equation", "Bernoulli's equation", True),
        ("Bernoulli‘s equation", "Bernoulli’s equation", True),
        ("the mass\nconservation rule", "mass conservation", True),
        ("(continuity)!", "continuity", True),
        ("the flow is discontinuity free", "continuity", False),
        ("continuityx", "continuity", False),
        ("indifference", "difference", False),
        ("anything at all", "  ", False),
    ],
)
def test_mentions_matches_whole_words_only(text: str, phrase: str, found: bool) -> None:
    assert mentions(text, phrase) is found


def test_formula_names_are_the_name_and_the_non_blank_aliases() -> None:
    step = build.fluid().steps[0]
    blank = step.model_copy(
        update={"formula": step.formula.model_copy(update={"aliases": [" ", "continuity"]})}
    )

    assert formula_names(blank) == ("continuity equation", "continuity")


def test_a_step_name_naming_another_steps_formula_is_replaced() -> None:
    script = build.fluid()
    steps = list(script.steps)
    steps[0] = steps[0].model_copy(update={"name": "Before using Bernoulli"})

    names = safe_step_names(script.model_copy(update={"steps": steps}))

    assert names == ["Step 1", script.steps[1].name, script.steps[2].name]
