"""2026-07-11 feedback spec §2 — deterministic internals gate on the narrative.

The gate is the belt-and-suspenders layer under the prompt fix: even if the
LLM leaks ledger internals (canonical keys, credit/weight decimals, dock
values), the served narrative must not contain them.

Study-prep 2026-08-23 (user ruling): numeric GRADES are now scrubbed too —
percentages the topic list used to show are no longer exempt. This file keeps
the ledger-internals contract; the grade-number pattern inventory (positives,
negatives, and the quotes exemption) lives in ``test_topic_narrative_numbers``.
"""

from __future__ import annotations

import pytest

from apollo.overseer.topic_narrative import sanitize_narrative

pytestmark = pytest.mark.unit

# The exact leak observed live on staging (attempt 62, MGMT course).
_LEAKY = (
    "You clearly explained the directional relationship between upstream and "
    "downstream as movement from source to destination "
    "(proc_explain_directionality, credit 0.80, weight 0.77). You also "
    "successfully described why this matters "
    "(proc_explain_causality, credit 0.90, weight 0.23).\n\n"
    "No points were docked for errors (misconception dock: 0.000)."
)
_KEYS = ["proc_explain_directionality", "proc_explain_causality"]


def test_strips_observed_staging_leak():
    out = sanitize_narrative(_LEAKY, canonical_keys=_KEYS)
    assert "proc_explain_directionality" not in out
    assert "proc_explain_causality" not in out
    assert "credit" not in out.lower()
    assert "weight 0.77" not in out
    # The internal fragment goes; the plain-English word "docked" is fine.
    assert "dock: 0.000" not in out
    assert "0.80" not in out and "0.23" not in out and "0.000" not in out
    # Prose survives, including the sentence that lost its parenthetical.
    assert "directional relationship" in out
    assert "No points were docked for errors" in out


def test_no_empty_parens_or_dangling_punctuation_left_behind():
    out = sanitize_narrative(_LEAKY, canonical_keys=_KEYS)
    assert "()" not in out
    assert "( ," not in out and "(, " not in out
    assert " ." not in out and " ," not in out


def test_percentages_are_no_longer_preserved():
    """Reversed by the study-prep ruling (2026-08-23). This test used to assert
    the opposite — percentages were the topic list's own numbers and were kept
    deliberately. Students now see a proficiency band and never a number, so a
    percentage in the prose contradicts the report they are looking at. The
    full pattern inventory lives in ``test_topic_narrative_numbers.py``.
    """
    text = "You earned 80% on the causality topic and 100% on the definition."
    # Whole-string equality, never a substring assertion: the review wave found
    # that "80% not in out" hid the broken residue this used to serve
    # ("on the causality topic and on the definition."). A grade statement is
    # now removed WHOLE, and the only way to see that is to assert the whole
    # output.
    assert sanitize_narrative(text, canonical_keys=_KEYS) == ""


def test_inline_scoring_fragments_without_parens_are_stripped():
    text = "That topic had credit=0.80 and weight: 0.77 overall."
    out = sanitize_narrative(text, canonical_keys=[])
    assert "0.80" not in out and "0.77" not in out
    assert "credit" not in out.lower() and "weight" not in out.lower()


def test_physics_weight_prose_is_not_stripped():
    # "weight" as a physics word (no 0-1 decimal after it) must survive.
    text = "The weight of the fluid column ($w = mg$) pushes down, so weight = mg."
    assert sanitize_narrative(text, canonical_keys=[]) == text


def test_math_spans_preserved():
    text = "Bernoulli: $P + 0.5 \\rho v^2 = const$ along a streamline."
    assert sanitize_narrative(text, canonical_keys=[]) == text


def test_idempotent():
    once = sanitize_narrative(_LEAKY, canonical_keys=_KEYS)
    assert sanitize_narrative(once, canonical_keys=_KEYS) == once


def test_backticked_keys_stripped():
    text = "You missed `def.def_future_shock` here."
    out = sanitize_narrative(text, canonical_keys=["def.def_future_shock"])
    assert "def_future_shock" not in out
    assert "`" not in out


def test_general_bucket_key_and_empty_keys_are_safe():
    text = "Other issues were minor."
    assert sanitize_narrative(text, canonical_keys=["_general", ""]) == text


def test_empty_and_placeholder_text_untouched():
    assert sanitize_narrative("", canonical_keys=[]) == ""
    placeholder = "[Diagnostic narrative unavailable — the grade above is still accurate.]"
    assert sanitize_narrative(placeholder, canonical_keys=[]) == placeholder


def test_out_of_range_decimals_survive():
    text = "The weight 1.5 factor was applied to a weight 2.5 kg mass."
    assert sanitize_narrative(text, canonical_keys=[]) == text


def test_full_credit_scoring_decimals_stripped():
    out = sanitize_narrative("That topic had credit 1.00 and weight 1.0.", canonical_keys=[])
    assert "1.00" not in out and "1.0" not in out
    assert "credit" not in out.lower() and "weight" not in out.lower()


def test_boundary_fragment_leaves_no_stray_whitespace():
    assert sanitize_narrative("Text ends with weight 0.5", canonical_keys=[]) == "Text ends with"


# ── plain-word canonical keys (prod attempt 274, 2026-12-07) ────────────────
#
# Problem `andes_fluids14_balloon_load` keys three reference steps
# `equilibrium`, `balance` and `solve`. Stripping those bare deleted the
# narrator's own verbs and served "used to for the load's mass." A key is
# stripped bare only when it cannot be an English word.

_BALLOON_KEYS = [
    "f_buoyancy",
    "f_balloon_weight",
    "f_load",
    "equilibrium",
    "buoyancy_size",
    "balloon_weight_size",
    "balance",
    "solve",
]


@pytest.mark.parametrize(
    "text",
    [
        "You clearly identified the key vertical forces and used equilibrium to solve "
        "for the load’s mass.",
        "Revise your explanation by writing out the full force-balance equation and "
        "then solve that equation step by step.",
        "You stated that the forces balance, which tells Apollo the balloon is in "
        "equilibrium with net force zero.",
    ],
)
def test_plain_word_keys_do_not_delete_prose(text):
    # Whole-string equality: a substring check is what hid this class of damage.
    assert sanitize_narrative(text, canonical_keys=_BALLOON_KEYS) == text


@pytest.mark.parametrize(
    "key",
    # Every plain-word key present on prod problems when this was fixed.
    [
        "solve", "incompressible", "bernoulli", "steady", "horizontal", "equilibrium",
        "balance", "cavitation", "limit", "discharge", "head", "combine", "speed",
    ],
)  # fmt: skip
def test_each_prod_plain_word_key_survives_bare(key):
    text = f"You showed the {key} idea clearly."
    assert sanitize_narrative(text, canonical_keys=[key]) == text


def test_backticked_plain_word_key_is_still_stripped():
    out = sanitize_narrative("You missed the `solve` step here.", canonical_keys=["solve"])
    assert out == "You missed the step here."


def test_identifier_shaped_keys_still_stripped_beside_plain_word_keys():
    text = "You covered f_buoyancy and went on to solve for the mass."
    out = sanitize_narrative(text, canonical_keys=_BALLOON_KEYS)
    assert out == "You covered and went on to solve for the mass."


@pytest.mark.parametrize("key", ["step2", "netForce", "def.head", "eq_bernoulli"])
def test_identifier_shapes_are_stripped_bare(key):
    out = sanitize_narrative(f"You explained {key} well.", canonical_keys=[key])
    assert key not in out


def test_quote_gate_keeps_a_span_containing_a_plain_word_key():
    """The gate drops any quote the sanitizer would rewrite, so the bare strip
    also silently discarded grounded student quotes on these problems."""
    from apollo.overseer.diagnostic import _gate_topic_quote

    span = "then you solve for the mass of the load"
    assert _gate_topic_quote(span, evidence_span=span, canonical_keys=_BALLOON_KEYS) == span
