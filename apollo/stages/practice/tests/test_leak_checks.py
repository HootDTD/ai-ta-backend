"""Rule 5: nothing Hoot sends gives away a value of a step that is still open."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from apollo.stages.model import GUIDED, WALKTHROUGH
from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.practice.leak_checks import (
    LeakContext,
    check_draft,
    leak_context,
    scrub_script_text,
)
from apollo.stages.practice.tests import _builders
from apollo.stages.script_schema import (
    StoredNumericCheck,
    StoredScript,
    evaluation_inputs,
)


def _context(
    script: StoredScript | None = None, *, student_text: str = "", writer_text: str = ""
) -> LeakContext:
    script = script or _builders.fluid()
    facts = _builders.ibp_facts() if script is _builders.ibp() else _builders.fluid_facts()
    state = _builders.opened(script).state
    return leak_context(
        script,
        state,
        stage=WALKTHROUGH,
        problem=facts,
        student_text=student_text,
        writer_text=writer_text,
    )


def _check(reply: str, context: LeakContext | None = None, **kwargs: object) -> list[str]:
    return check_draft(
        reply,
        kwargs.get("citations", []),  # type: ignore[arg-type]
        context or _context(),
        WALKTHROUGH,
        kwargs.get("offered_ids", ()),  # type: ignore[arg-type]
        False,
    )


def _pressure() -> StoredNumericCheck:
    check = _builders.fluid().steps[2].checks[0]
    assert isinstance(check, StoredNumericCheck)
    return check


def _written_answers() -> st.SearchStrategy[str]:
    """Numbers near the fluid problem's two answers (4 m/s, 194000 Pa), written many ways."""
    speed = st.sampled_from(["4", "4.0", "4.00", "3.99", "4.001", "8/2", "16/4", "4e0", "sqrt(16)"])
    pressure = st.sampled_from(
        ["194000", "194,000", "194 000", "1.94e5", "1.94 x 10^5", "194", "0.194", "193999.6"]
        + ["194001", "1.9e5", "194 thousand", "388000/2", "sqrt(37636000000)", "1940"]
    )
    unit = st.sampled_from(
        ["", " m/s", " cm/s", " km/h", " Pa", " kPa", " MPa", " Nm^-2", " blorps", " s", " %"]
    )
    lead = st.sampled_from(["", "v2 = ", "P2 = ", "P_2 = ", "$", "about "])
    return st.builds("{}{}{}".format, lead, speed | pressure, unit)


@settings(max_examples=600, deadline=None)
@given(written=_written_answers())
@example("P2 = 194 kPa")
@example("sqrt(16) m/s")
def test_every_answer_judge_numeric_accepts_is_flagged(written: str) -> None:
    script = _builders.fluid()
    accepted = [
        check.symbol
        for step in (script.steps[0], script.steps[2])
        for check in step.checks
        if isinstance(check, StoredNumericCheck)
        and judge_numeric(written, check, inputs=evaluation_inputs(step, 0)).is_accepted
    ]

    if accepted:
        assert _check(f"The answer is {written}.") == ["number"]


@pytest.mark.parametrize(
    "reply",
    [
        "You should get 194000 blorps.",
        "The pressure is 194000.",
        "That is 194000 m/s.",
        "It is 4 gigafurlongs.",
    ],
)
def test_right_value_with_unknown_or_wrong_unit_is_still_flagged(reply: str) -> None:
    assert _check(reply) == ["number"]


@pytest.mark.parametrize(
    "written",
    [
        "So you should get 194000 Pa.",
        "P2 = 194000.0 Pa",
        "$P_2 = 194000\\,\\text{Pa}$",
        "P2 = 1.94e5 Pa",
        "P2 = 1.94 × 10^5 Pa",
        "$1.94 \\times 10^{5}$",
        "19.4 × 10⁴ Pa",
        "194,000 Pa",
        "194 000 Pa",
        "that is 388000/2",
        "$\\frac{388000}{2}$",
        "which is 194 kPa",
        "0.194 MPa",
        "1940 hPa",
        "v2 = 4,0 m/s",
        "400 cm/s",
        "about 14.4 km/h",
        "it is $\\sqrt{16}$ m/s",
    ],
)
def test_known_disclosure_formats_are_flagged(written: str) -> None:
    assert _check(written) == ["number"]


@pytest.mark.parametrize(
    "written",
    [
        "it comes out near 1.9e5 Pa",  # too coarse to be accepted either
        "one hundred and ninety-four thousand pascals",  # spelled out
        "the digits are one, nine, four, then three zeros",
        "your value is 6000 too high",  # derived from the student's own number
        "$200000 - 500 \\cdot 12$",  # an unevaluated expression
    ],
)
def test_forms_the_reader_cannot_see_are_documented_misses(written: str) -> None:
    assert _check(written) == []


def test_single_digit_label_is_not_a_leak_but_an_answer_is() -> None:
    for harmless in ("Look at good 4 first.", "Step 4: go on.", "4. Then stop.", "Use x_4 here."):
        assert _check(harmless) == [], harmless
    for answer in ("the answer is 4", "step 4 m/s", "you get 4.", "case 40 gives 4"):
        assert _check(answer) == ["number"], answer


def test_numbers_the_student_can_already_see_are_allowed() -> None:
    seen = "Use $v_1 = 2.0$ m/s, $A_1 = 0.01$ m^2, $A_2 = 0.005$ and $P_1 = 200000$ Pa."

    assert _check(seen) == []
    assert _check("You wrote 7.5 m/s.", _context(student_text="is it 7.5 m/s?")) == []


def test_a_closed_step_value_may_be_repeated_but_not_an_open_one() -> None:
    script = _builders.fluid()
    closed = _builders.play(script, "v2 = 4 m/s")[-1].state
    context = leak_context(script, closed, stage=WALKTHROUGH, problem=_builders.fluid_facts())

    assert _check("Right, v2 = 4 m/s.", context) == []
    assert _check("Next, P2 = 194000 Pa.", context) == ["number"]


def test_stating_the_shown_formula_is_not_a_token_run() -> None:
    step = _builders.fluid().steps[0]
    check = step.checks[0]
    assert isinstance(check, StoredNumericCheck)
    shown = f"Use ${step.formula.display}$ here."
    substituted = "$v_2 = \\frac{A_1 \\cdot v_1}{A_2} = \\frac{0.01 \\cdot 2}{0.005}$"

    assert _check(shown, _context(writer_text=step.formula.display)) == []
    assert _check(substituted, _context(writer_text=step.formula.display)) == ["token_run"]
    assert _check(shown) == ["token_run"]


def test_weak_check_flags_only_next_to_symbol_equals_or_unit() -> None:
    weak = _context()
    weak = replace(
        weak,
        open_checks=tuple(
            replace(item, check=item.check.model_copy(update={"leak_check": "weak"}))
            if isinstance(item.check, StoredNumericCheck)
            else item
            for item in weak.open_checks
        ),
    )

    for flagged in ("v2 = 4", "v2 is 4", "it gives = 4", "that is 4 m/s"):
        assert _check(flagged, weak) == ["number"], flagged
    for harmless in ("There are 4 things to notice.", "Read section 4 of 4."):
        assert _check(harmless, weak) == [], harmless


def test_weak_check_lets_a_given_be_listed_but_not_the_symbol_be_solved() -> None:
    context = _context()
    given_is_answer = replace(
        context,
        given=context.given | {Decimal(4)},
        open_checks=tuple(
            replace(item, check=item.check.model_copy(update={"leak_check": "weak"}))
            if isinstance(item.check, StoredNumericCheck)
            else item
            for item in context.open_checks
        ),
    )

    assert _check("Given: h = 4 m/s.", given_is_answer) == []
    assert _check("So v2 = 4 m/s.", given_is_answer) == ["number"]


@pytest.mark.parametrize(
    "reply",
    [
        "So $v = e^x$.",
        "Then v = e^x, and you continue.",
        "$$F(x) = (x-1)e^x + C$$",
        "the result is $(x - 1) e^{x}$",
        "F = x e^x - e^x so you are done",
    ],
)
def test_open_symbolic_answer_in_a_math_span_is_flagged(reply: str) -> None:
    assert "symbolic" in _check(reply, _context(_builders.ibp()))


@pytest.mark.parametrize(
    "reply", ["Take $dv = e^x dx$.", "Choose $u = x$ first.", "The integrand is $x e^x$."]
)
def test_setting_up_the_parts_is_not_a_symbolic_leak(reply: str) -> None:
    assert _check(reply, _context(_builders.ibp())) == []


def test_withheld_idea_text_repeated_word_for_word_is_flagged() -> None:
    idea = _builders.fluid().steps[1].checks[0]

    assert _check(f"Note: {idea.expected_text}") == ["token_run"]  # type: ignore[union-attr]


def test_leak_in_a_citation_excerpt_is_flagged() -> None:
    chips = [{"label": "[Notes, p. 3]", "excerpts": ["the outlet pressure is 194 kPa"]}]

    assert _check("See the notes.", citations=chips) == ["number"]


def test_a_source_marker_page_is_not_a_leak_and_an_unknown_source_id_is_flagged() -> None:
    assert _check("See [Fluid Notes, Week 3, p. 4] and [S1].", offered_ids=("S1",)) == []
    assert _check("See [S2].", offered_ids=("S1",)) == ["citation"]


def test_an_overlong_reply_is_not_let_through_unscanned() -> None:
    assert _check("word " * 2000 + "194000") == ["number"]


def test_scrub_drops_script_text_that_states_an_open_value() -> None:
    context = _context()

    assert scrub_script_text("Watch the area ratio.", context) == "Watch the area ratio."
    assert scrub_script_text("You should land on 194000 Pa.", context) is None


def test_the_stages_not_built_yet_refuse_to_pass_a_draft() -> None:
    with pytest.raises(NotImplementedError):
        check_draft("fine", [], _context(), GUIDED, (), False)
