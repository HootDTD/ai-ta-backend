"""Under "grade on reasoning" the grader never sees a number the dialogue worked
out (spec rule 18), so it cannot tell a right result from a wrong one."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from apollo.overseer.reasoning_guard import given_numbers, mask_numbers, original_span

pytestmark = pytest.mark.unit

_PROBLEM = SimpleNamespace(
    problem_text="Water (density 1000 kg/m³) at 200 000 Pa flows at 2.0 m/s from 0.01 m² to 0.005 m².",
    given_values={"A1": 0.01, "A2": 0.005, "P1": 200000.0, "v1": 2.0, "rho": 1000.0},
)
_GIVEN = given_numbers(_PROBLEM)
# Values no problem above states and no formula constant takes.
_WORKED_OUT = st.integers(5, 10**7).filter(lambda n: n not in _GIVEN and n != 100)


@pytest.mark.parametrize(
    "text, shown",
    [
        ("The pressure is 194000 Pa.", "The pressure is # Pa."),
        ("P2 = 194,000 Pa", "P2 = # Pa"),
        ("about 1.94e5", "about #"),
        ("so v2 = 4 m/s", "so v2 = # m/s"),
        ("so v2 = 4m/s", "so v2 = #m/s"),
        ("NX = 100 - 120 = -20", "NX = # - # = #"),
        ("h = (b - a)/n", "h = (b - a)/n"),
        ("P2 = P1 + 1/2 rho (v1^2 - v2^2)", "P2 = P1 + 1/2 rho (v1^2 - v2^2)"),
        ("T = (h/2)(f0 + 2 f1 + 2 f2 + f3)", "T = (h/2)(f0 + 2 f1 + 2 f2 + f3)"),
        ("y = 2x^3 and V = 4/3 pi r^3", "y = 2x^3 and V = 4/3 pi r^3"),
        ("\\frac{1}{2} rho v²", "\\frac{1}{2} rho v²"),
        ("divide by the deflator and multiply by 100", "divide by the deflator and multiply by #"),
        ("nominal/deflator*100", "nominal/deflator*100"),
        ("at 2.0 m/s it starts at 200000 Pa", "at 2.0 m/s it starts at 200000 Pa"),
        ("A1 v1 = A2 v2", "A1 v1 = A2 v2"),
        ("so the value is .75", "so the value is #"),
        ("x = -.5 m", "x = # m"),
        ("so it comes to 1/4.", "so it comes to #."),
        ("I = -3/2", "I = #"),
        ("V = 1/2 rho v^2", "V = 1/2 rho v^2"),
        ("the antiderivative is -1/2 e^(-2x).", "the antiderivative is -1/2 e^(-2x)."),
    ],
)
def test_only_worked_out_numbers_are_hidden(text: str, shown: str) -> None:
    assert mask_numbers(text, _GIVEN) == shown


def test_givens_come_from_the_problem_text_and_given_values_only() -> None:
    assert given_numbers(SimpleNamespace(problem_text="Find x when a = 7.")) == {7.0}
    assert {0.005, 200000.0, 1000.0} <= _GIVEN


@given(right=_WORKED_OUT, wrong=_WORKED_OUT)
@example(right=194000, wrong=206000)
def test_two_transcripts_differing_only_in_results_read_the_same(right: int, wrong: int) -> None:
    line = "Continuity gives the speed, then Bernoulli gives P2 = {} Pa, so about {}."

    assert mask_numbers(line.format(right, right), _GIVEN) == mask_numbers(
        line.format(wrong, wrong), _GIVEN
    )


@given(
    text=st.text(alphabet="abP v2=+-/^*().,0123456789\n", min_size=1, max_size=60),
    bounds=st.tuples(st.integers(0, 60), st.integers(1, 30)),
)
def test_a_quote_of_the_masked_message_maps_back_to_the_students_words(
    text: str, bounds: tuple[int, int]
) -> None:
    masked = mask_numbers(text, _GIVEN)
    start = bounds[0] % len(masked)
    quote = masked[start : start + bounds[1]]

    restored = original_span(quote, [text], _GIVEN)

    assert restored in text
    assert original_span(masked, [text], _GIVEN) == text


def test_a_quote_found_in_no_message_is_returned_unchanged() -> None:
    assert original_span("never said", ["P2 = 194000"], _GIVEN) == "never said"
    assert original_span("# Pa", ["no numbers here"], _GIVEN) == "# Pa"
