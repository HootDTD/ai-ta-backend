"""Rule 18, the note half: a wrong final number is pointed out, and only a wrong one."""

from __future__ import annotations

from decimal import Decimal

import pytest

from apollo.stages.number_note import build_note
from apollo.stages.number_reader import Stated, StatedValues, numeric_checks
from apollo.stages.rounding import format_value
from apollo.stages.script_schema import Answer, StoredScript
from apollo.stages.tests.test_script_eval import _load, _run, _stored

_UNCHANGED = "This check did not change your grade."


def _script(name: str = "fluid_bernoulli_01") -> StoredScript:
    return _stored(_run(*_load(name)))


def _said(number: str, unit: str = "", quote: str | None = None) -> Stated:
    return Stated(number, unit, quote if quote is not None else f"{number} {unit}".strip())


def _note(
    final: Stated | None,
    earlier: dict[str, Stated] | None = None,
    *,
    messages: tuple[str, ...] = (),
    script: StoredScript | None = None,
) -> str | None:
    return build_note(script or _script(), StatedValues(final, earlier or {}), messages)


def test_wrong_final_number_is_pointed_out() -> None:
    assert _note(_said("206", "kPa")) == (
        "Your final value, P2 = 206 kPa, is not right. "
        'Look again at the step "Pressure at the narrow section". ' + _UNCHANGED
    )


def test_note_names_the_first_step_that_went_wrong() -> None:
    assert _note(_said("206", "kPa"), {"v2": _said("1", "m/s")}) == (
        "Your final value, P2 = 206 kPa, is not right. "
        'The first value that does not match is at the step "Speed at the narrow section", '
        "where you wrote v2 = 1 m/s. " + _UNCHANGED
    )


def test_a_right_earlier_value_is_not_blamed() -> None:
    note = _note(_said("206", "kPa"), {"v2": _said("4", "m/s")})

    assert note is not None and "v2" not in note
    assert 'Look again at the step "Pressure at the narrow section".' in note


@pytest.mark.parametrize(
    "final",
    [
        _said("194", "kPa"),
        _said("194000"),
        _said("2 x 10^5", "Pa"),
        _said("194", "KPA"),
        None,
    ],
    ids=["correct", "unit-missing", "too-coarse", "unit-unknown", "not-stated"],
)
def test_only_a_miss_makes_a_note(final: Stated | None) -> None:
    messages = (final.quote,) if final else ()

    assert _note(final, messages=messages) is None


@pytest.mark.parametrize("value", ["0.25", "0.8", "0.666667", "0.571429", "0.5"])
def test_final_answer_equal_to_another_steps_value_is_noted(value: str) -> None:
    final = _said(value, quote=f"T = {value}")

    note = _note(final, messages=(final.quote,), script=_script("calc_trapezoid_04"))

    assert note is not None and f"Your final value, T = {value}, is not right." in note


def test_an_earlier_value_equal_to_another_steps_value_is_named() -> None:
    note = _note(_said("0.9"), {"f1": _said("0.5")}, script=_script("calc_trapezoid_04"))

    assert note is not None and "where you wrote f1 = 0.5." in note


@pytest.mark.parametrize(
    "final",
    [_said("6", "kPa", "P2 = 200 - 6 = 194 kPa"), _said("28.1", "", "P2 = 28.1 psi")],
    ids=["quote-is-right", "quote-unit-unknown"],
)
def test_a_right_quote_beats_a_bad_copy(final: Stated) -> None:
    assert _note(final) is None


def test_the_right_value_replaced_by_a_wrong_one_is_noted() -> None:
    """A right value the student later replaced does not excuse the final one."""
    messages = ("P2 = 194 kPa", "wait, I redid it. P2 = 206 kPa")

    note = _note(_said("206", "kPa", "P2 = 206 kPa"), messages=messages)

    assert note is not None and "P2 = 206 kPa, is not right." in note


def test_the_wrong_value_replaced_by_a_right_one_is_not_noted() -> None:
    messages = ("P2 = 206 kPa", "wait, I redid it. P2 = 194 kPa")

    assert _note(_said("206", "kPa", messages[0]), messages=messages) is None


@pytest.mark.parametrize(
    "final",
    [_said("206 or 207", "kPa"), _said("\u00b2", "kPa")],
    ids=["ambiguous", "no-number"],
)
def test_a_reading_that_is_not_certainly_a_miss_gets_no_note(final: Stated) -> None:
    assert _note(final, messages=(final.quote,)) is None


def test_a_right_answer_in_another_message_stands() -> None:
    messages = ("I first got 206 kPa", "I redid it and P2 = 194 kPa")

    assert _note(_said("206", "kPa", messages[0]), messages=messages) is None


@pytest.mark.parametrize(
    "update",
    [
        {"kind": "conceptual"},
        {"answer": Answer(symbol=None, unit=None)},
        {"answer": Answer(symbol="Q", unit=None)},
    ],
    ids=["not-numeric", "no-answer-symbol", "no-check-for-the-answer"],
)
def test_script_without_a_numeric_answer_gets_no_note(update: dict[str, object]) -> None:
    script = _script().model_copy(update=update)

    assert _note(_said("206", "kPa"), script=script) is None


@pytest.mark.parametrize(
    ("name", "final", "earlier"),
    [
        ("fluid_bernoulli_01", _said("206", "kPa"), {"v2": _said("1", "m/s")}),
        ("macro_real_gdp_growth", _said("3.756"), {}),
    ],
    ids=["wrong", "wrong-unit"],
)
def test_note_holds_no_expected_value(name: str, final: Stated, earlier: dict[str, Stated]) -> None:
    script = _script(name)

    note = _note(final, earlier, script=script)

    assert note is not None
    for _, check in numeric_checks(script):
        expected = Decimal(check.expected_value)
        for hidden in (check.expected_value, format_value(expected), format_value(expected, 3)):
            assert hidden not in note
        assert check.worked_line not in note
        assert check.expression not in note


def test_a_value_the_student_went_back_to_is_judged_from_its_last_mention() -> None:
    """A right value given between two mentions of a wrong one was replaced."""
    messages = ("P2 = 206 kPa", "P2 = 194 kPa", "no, P2 = 206 kPa")

    note = _note(_said("206", "kPa", "P2 = 206 kPa"), messages=messages)

    assert note is not None and "P2 = 206 kPa, is not right." in note


def test_a_right_value_in_the_quotes_own_message_stands() -> None:
    """The model may quote the value a student corrected in the same message."""
    messages = ("I first got 206 kPa, but P2 = 194 kPa",)

    assert _note(_said("206", "kPa", "206 kPa"), messages=messages) is None


def test_the_quote_is_found_in_a_message_however_it_was_spaced() -> None:
    """Not finding it would let the right value it replaced excuse it."""
    messages = ("P2 = 194 kPa", "redone:\nP2  =  206 kPa")

    note = _note(_said("206", "kPa", "P2 = 206 kPa"), messages=messages)

    assert note is not None and "P2 = 206 kPa, is not right." in note
