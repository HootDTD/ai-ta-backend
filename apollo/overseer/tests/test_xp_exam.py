"""Exam XP: today's formula x 1.25 (spec "XP"), floored once."""

from __future__ import annotations

import math
from fractions import Fraction

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apollo.overseer.xp import compute_exam_xp, compute_xp_earned

pytestmark = pytest.mark.unit

_MULTIPLIERS = {"intro": Fraction(1), "standard": Fraction(3, 2), "hard": Fraction(2)}
_SCORES = st.integers(min_value=-1000, max_value=10_000)
_DIFFICULTIES = st.sampled_from(sorted(_MULTIPLIERS))


@given(score=_SCORES, difficulty=_DIFFICULTIES, is_reattempt=st.booleans())
def test_exam_xp_is_the_formula_times_1_25_floored_once(
    score: int, difficulty: str, is_reattempt: bool
) -> None:
    repeat = Fraction(1, 4) if is_reattempt else Fraction(1)
    exact = max(0, score) * _MULTIPLIERS[difficulty] * repeat * Fraction(5, 4)

    xp = compute_exam_xp(overall_score=score, difficulty=difficulty, is_reattempt=is_reattempt)

    assert xp == math.floor(exact)


@given(score=_SCORES, difficulty=_DIFFICULTIES, is_reattempt=st.booleans())
def test_exam_xp_is_never_below_teach_xp_and_never_negative(
    score: int, difficulty: str, is_reattempt: bool
) -> None:
    exam = compute_exam_xp(overall_score=score, difficulty=difficulty, is_reattempt=is_reattempt)
    teach = compute_xp_earned(overall_score=score, difficulty=difficulty, is_reattempt=is_reattempt)

    assert exam >= teach >= 0


def test_unknown_difficulty_raises() -> None:
    with pytest.raises(ValueError, match="unknown difficulty 'expert'"):
        compute_exam_xp(overall_score=80, difficulty="expert", is_reattempt=False)


@pytest.mark.parametrize(
    ("score", "difficulty", "is_reattempt", "xp"),
    [
        (90, "intro", False, 90),
        (90, "standard", False, 135),
        (100, "hard", False, 200),
        (100, "standard", True, 37),
        (65, "standard", False, 97),
        (-5, "intro", False, 0),
    ],
)
def test_compute_xp_earned_unchanged(
    score: int, difficulty: str, is_reattempt: bool, xp: int
) -> None:
    assert (
        compute_xp_earned(overall_score=score, difficulty=difficulty, is_reattempt=is_reattempt)
        == xp
    )
