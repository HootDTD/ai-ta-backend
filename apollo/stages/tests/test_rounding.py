"""Rule 10: a result that differs from the expected value only by rounding is accepted."""

from __future__ import annotations

from decimal import ROUND_DOWN, ROUND_HALF_DOWN, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from apollo.stages.rounding import (
    CARRY_SIG_FIGS,
    accept,
    format_value,
    half_unit,
    is_too_coarse,
    needed_sig_figs,
    written_sig_figs,
)

_VALUES = st.decimals(min_value=-(10**9), max_value=10**9, places=8)
_PLACES = st.integers(min_value=-6, max_value=6)
_ZERO = Decimal(0)


def _accept(expected: str, written: str, quantum: str, tol: str = "0") -> bool:
    return accept(Decimal(expected), Decimal(written), Decimal(quantum), Decimal(tol))


@given(
    expected=_VALUES,
    place=_PLACES,
    mode=st.sampled_from([ROUND_HALF_UP, ROUND_HALF_EVEN, ROUND_HALF_DOWN, ROUND_DOWN]),
)
def test_any_rounding_or_truncation_of_expected_is_accepted(
    expected: Decimal, place: int, mode: str
) -> None:
    quantum = Decimal(1).scaleb(place)
    assert accept(expected, expected.quantize(quantum, rounding=mode), quantum, _ZERO)


@given(expected=_VALUES, place=_PLACES, direction=st.sampled_from([-2, 2]))
def test_two_units_off_is_rejected_when_tolerance_is_zero(
    expected: Decimal, place: int, direction: int
) -> None:
    quantum = Decimal(1).scaleb(place)
    written = expected.quantize(quantum, rounding=ROUND_HALF_UP) + direction * quantum
    assert not accept(expected, written, quantum, _ZERO)


@pytest.mark.parametrize(
    ("expected", "written", "quantum", "tol"),
    [
        ("162555", "162180", "1", "0"),
        ("162555", "162525", "1", "0"),
        ("162555", "163125", "1", "0"),
        ("162555", "164180", "1", "0"),
        ("162555", "103695", "1", "0"),
        ("19.80908882", "19.9", "0.1", "0"),
        ("19.80908882", "19.6", "0.1", "0"),
        ("19.80908882", "20.0", "0.1", "0"),
        ("0.6970238", "0.6931", "0.0001", "0.00025"),
        ("0.6970238", "0.7083", "0.0001", "0.00025"),
        ("0.6970238", "0.704", "0.001", "0.00025"),
    ],
)
def test_measured_wrong_answers_are_rejected(
    expected: str, written: str, quantum: str, tol: str
) -> None:
    assert not _accept(expected, written, quantum, tol)


@pytest.mark.parametrize("written", ["0.69702", "0.69703", "0.6970", "0.697", "0.6971"])
def test_a_value_carried_from_rounded_earlier_results_is_accepted(written: str) -> None:
    quantum = Decimal(1).scaleb(-(len(written) - 2))
    assert accept(Decimal("0.6970238"), Decimal(written), quantum, Decimal("0.00025"))


@pytest.mark.parametrize("sign", ["", "-"])
def test_half_way_cases_use_decimal_not_float(sign: str) -> None:
    assert _accept(f"{sign}2.675", f"{sign}2.68", "0.01")
    assert _accept(f"{sign}2.675", f"{sign}2.67", "0.01")
    assert not _accept(f"{sign}2.675", f"{sign}2.69", "0.01")


def test_an_exact_answer_is_compared_without_a_rounding_allowance() -> None:
    assert _accept("0.3333333333333333333333", "0.33333333333", "0")
    assert not _accept("0.3333333333333333333333", "0.333", "0")
    assert _accept("0.3333333333333333333333", "0.333", "0", tol="0.001")
    assert _accept("0", "0", "0")


def test_zero_counts_as_positive_for_the_direction_of_truncation() -> None:
    assert _accept("0", "0.05", "0.1")
    assert not _accept("0", "-0.1", "0.1")


@pytest.mark.parametrize(
    ("expected", "written", "quantum"),
    [
        ("0.5", "1", "1"),
        ("0.5", "0", "1"),
        ("0.8", "0", "1"),
        ("0.9", "1", "1"),
        ("0.25", "0.3", "0.1"),
        ("162555", "160000", "10000"),
        ("162555", "200000", "100000"),
        ("0.6970238", "0.70", "0.01"),
        ("0.6970238", "0.7", "0.1"),
    ],
)
def test_coarse_rounding_of_a_short_value_is_too_coarse(
    expected: str, written: str, quantum: str
) -> None:
    assert is_too_coarse(Decimal(expected), Decimal(written), Decimal(quantum))


@pytest.mark.parametrize(
    ("expected", "written", "quantum"),
    [
        ("162555", "163000", "1000"),
        ("0.6970238", "0.697", "0.001"),
        ("0.5", "0.50", "0.01"),
        ("13", "13.0", "0.1"),
        ("0.5", "0.5", "0"),
        # 20 m/s in km/h, through a factor no Decimal holds exactly.
        ("71.99999999999999999999999999", "72", "1"),
    ],
)
def test_three_figures_or_every_digit_is_fine_enough(
    expected: str, written: str, quantum: str
) -> None:
    assert not is_too_coarse(Decimal(expected), Decimal(written), Decimal(quantum))


@given(value=_VALUES, place=_PLACES)
def test_exact_value_is_never_too_coarse(value: Decimal, place: int) -> None:
    assert not is_too_coarse(value, value, Decimal(1).scaleb(place))


def test_significant_figures_needed_and_written() -> None:
    assert needed_sig_figs(Decimal("162000")) == 3
    assert needed_sig_figs(Decimal("0.500")) == 1
    assert needed_sig_figs(Decimal(0)) == 1
    assert needed_sig_figs(Decimal("19.80908882")) == 6
    assert written_sig_figs(Decimal("0.0250"), Decimal("0.0001")) == 3
    assert written_sig_figs(Decimal(0), Decimal("0.1")) == 1
    assert written_sig_figs(Decimal("0.5"), Decimal(0)) > 6


def test_an_earlier_result_may_be_off_by_half_its_third_figure_unless_exact() -> None:
    assert CARRY_SIG_FIGS == 3
    assert half_unit(Decimal("0.6666666666"), CARRY_SIG_FIGS) == Decimal("0.0005")
    assert half_unit(Decimal("-162555"), CARRY_SIG_FIGS) == Decimal("500")
    assert half_unit(Decimal("0.25"), CARRY_SIG_FIGS) == 0
    assert half_unit(Decimal(0), CARRY_SIG_FIGS) == 0


@pytest.mark.parametrize(
    ("value", "shown"),
    [
        ("162555", "162555"),
        ("19.80908882", "19.8091"),
        ("2.500000", "2.5"),
        ("100", "100"),
        ("1162555", "1162560"),
        ("-0.0000123456789", "-0.0000123457"),
        ("-0.0", "0"),
        ("6.02E+23", "6.02E+23"),
    ],
)
def test_the_value_hoot_shows_has_no_padding_or_needless_exponent(value: str, shown: str) -> None:
    assert format_value(Decimal(value)) == shown
