"""Rule 12, the pipeline: which failures are repaired, discarded or retried (contracts 8)."""

from __future__ import annotations

import copy
from typing import Any

import pytest

from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.pipeline import (
    Authored,
    AuthoringOutage,
    Discard,
    author_problem,
)
from apollo.stages.authoring.spend import worst_case_call_usd
from apollo.stages.authoring.tests.test_checks_free import brief, fixture_draft
from apollo.stages.script_writer import Excerpt
from apollo.stages.tests.test_script_writer import APITimeoutError, _Client, _reply, _StatusError


def _solved() -> Any:
    return _reply(
        {
            "solution": "Worked steps.",
            "answer_value": "0.03169",
            "answer_unit": "m^3/s",
            "answer_expression": None,
            "conclusion": "Done.",
        }
    )


def _duplicate_step_ids() -> dict[str, Any]:
    """Passes the reply schema, fails the format check."""
    draft = copy.deepcopy(fixture_draft("numeric"))
    draft["reference_solution"][1]["id"] = draft["reference_solution"][0]["id"]
    return draft


def _undeclared_name() -> dict[str, Any]:
    """A format failure of the second check."""
    draft = copy.deepcopy(fixture_draft("numeric"))
    draft["script"]["steps"][0]["checks"][0]["expression"] = "sqrt(2*g*zz)"
    return draft


def _wrong_number() -> dict[str, Any]:
    draft = copy.deepcopy(fixture_draft("numeric"))
    draft["script"]["steps"][0]["checks"][0]["claimed_value"] = "99.0"
    return draft


async def _author(
    client: _Client, charged: list[Charge] | None = None, *excerpts: Excerpt
) -> Authored | Discard:
    async def on_charge(charge: Charge) -> None:
        if charged is not None:
            charged.append(charge)

    return await author_problem(
        brief(),
        difficulty="intro",
        code="stages_7",
        excerpts=excerpts,
        on_charge=on_charge,
        client=client,
    )


async def test_a_passing_problem_comes_back_with_its_script_and_its_cost() -> None:
    client = _Client(_reply(fixture_draft("numeric")), _solved())
    charged: list[Charge] = []

    authored = await _author(client, charged, Excerpt(3, "[Textbook, p. 4]", "Orifices."))

    assert isinstance(authored, Authored)
    assert authored.payload["id"] == "stages_7"
    assert authored.stored.kind == "numeric"
    assert authored.checks["kind"] == "numeric"
    assert authored.checks["residual_checked"] > 0
    assert authored.checks["repaired"] is False
    assert list(authored.charges) == charged
    assert [charge.purpose for charge in charged] == ["problem_writer", "cold_solve"]
    assert client.payload(0)["excerpts"][0]["doc_id"] == 3


@pytest.mark.parametrize("bad", [_duplicate_step_ids, _undeclared_name], ids=["format", "script"])
async def test_format_failure_gets_exactly_one_repair(bad: Any) -> None:
    client = _Client(_reply(bad()), _reply(fixture_draft("numeric")), _solved())

    authored = await _author(client)

    assert isinstance(authored, Authored) and authored.checks["repaired"] is True
    repair = client.payload(1)
    assert repair["previous_draft"] == bad() and repair["errors"]

    twice = _Client(_reply(bad()), _reply(bad()))
    discard = await _author(twice)

    assert isinstance(discard, Discard)
    assert (discard.check, discard.check_class, len(twice.sent)) == ("format", "format", 2)


async def test_correctness_failure_gets_no_repair() -> None:
    """A repair of a wrong number would only fit the number to the check."""
    client = _Client(_reply(_wrong_number()))

    discard = await _author(client)

    assert isinstance(discard, Discard)
    assert (discard.check, discard.check_class, len(client.sent)) == ("numbers", "correctness", 1)


@pytest.mark.parametrize(
    "unreadable", [_reply("not json"), _reply({"problem_text": "x"})], ids=["json", "schema"]
)
async def test_unreadable_writer_reply_gets_one_repair_then_a_format_discard(
    unreadable: Any,
) -> None:
    client = _Client(unreadable, _reply(fixture_draft("numeric")), _solved())

    assert isinstance(await _author(client), Authored)
    repair = client.payload(1)
    assert repair["previous_draft"] is None and repair["errors"]

    for second in (unreadable, _reply("{}", finish_reason="length")):
        client = _Client(unreadable, second)

        discard = await _author(client)

        assert isinstance(discard, Discard)
        assert (discard.check, len(client.sent)) == ("format", 2)


@pytest.mark.parametrize(
    "reply",
    [_reply("{}", finish_reason="length"), _reply("{}", refusal="I will not write that.")],
    ids=["truncated", "refusal"],
)
async def test_truncated_or_refused_writer_reply_is_a_format_discard_without_repair(
    reply: Any,
) -> None:
    client = _Client(reply)

    discard = await _author(client)

    assert isinstance(discard, Discard)
    assert (discard.check, len(client.sent)) == ("format", 1)
    assert "I will not" not in discard.reason


@pytest.mark.parametrize(
    ("kind", "reply"),
    [
        ("invalid_json", _reply("not json")),
        ("schema_mismatch", _reply({"problem_text": "x"})),
        ("truncated", _reply("{}", finish_reason="length")),
        ("refusal", _reply("{}", refusal="no")),
    ],
)
async def test_failed_writer_reply_is_charged_from_its_reported_usage(
    kind: str, reply: Any
) -> None:
    charged: list[Charge] = []

    await _author(_Client(reply, _reply("{}", finish_reason="length")), charged)

    first = charged[0]
    assert (first.purpose, first.error_kind) == ("problem_writer", kind)
    assert (first.tokens_in, first.tokens_out) == (1000, 200)
    assert 0 < first.cost_usd < worst_case_call_usd("problem_writer")


@pytest.mark.parametrize(
    "error", [APITimeoutError(), ConnectionError("reset"), _StatusError(429), _StatusError(400)]
)
async def test_a_provider_outage_is_not_a_discard(error: Exception) -> None:
    for before in ((), (_reply(fixture_draft("numeric")),)):
        charged: list[Charge] = []

        with pytest.raises(AuthoringOutage):
            await _author(_Client(*before, error), charged)

        assert len(charged) == len(before) + 1


async def test_timed_out_call_is_charged_at_worst_case() -> None:
    """A call that got no answer may still have been billed."""
    charged: list[Charge] = []

    with pytest.raises(AuthoringOutage) as outage:
        await _author(_Client(APITimeoutError()), charged)

    assert outage.value.kind == "timeout"
    assert [charge.cost_usd for charge in charged] == [worst_case_call_usd("problem_writer")]


async def test_a_refusal_to_go_on_stops_the_calls_and_every_made_call_is_reported() -> None:
    """``on_charge`` raising is how the worker and the comparison stop spending."""

    class Stop(Exception):
        pass

    reported: list[str] = []

    async def on_charge(charge: Charge) -> None:
        reported.append(charge.purpose)
        if charge.purpose == "cold_solve":
            raise Stop

    ideas = ("positive_terms", "p_series", "general_term", "lower_bound", "choose_series")
    graded = [i for i in (*ideas, "conclude") if i not in ("p_series", "general_term")]
    client = _Client(
        _reply(fixture_draft("conceptual")),
        _solved(),
        _reply({"ideas": [{"id": i, "present": True} for i in graded]}),
    )

    with pytest.raises(Stop):
        await author_problem(
            brief(), difficulty="intro", code="stages_7", on_charge=on_charge, client=client
        )

    assert reported == ["problem_writer", "cold_solve", "idea_compare"]
