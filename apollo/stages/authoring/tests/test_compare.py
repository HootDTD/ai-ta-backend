"""Choosing the problem writer: the same briefs for both models, within a hard budget."""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apollo.stages.authoring import compare
from apollo.stages.authoring.compare import (
    COMPARISON_BRIEFS,
    SMOKE_BRIEFS,
    BriefSpec,
    Candidate,
    load_packaged_brief,
    render_report,
    run_comparison,
    writer_row,
)
from apollo.stages.authoring.tests.test_checks_free import fixture_draft
from apollo.stages.tests.test_script_writer import APITimeoutError, _reply
from config import models

_SOL = Candidate("gpt-6.2-sol", "high", 16000, 240.0)
_ASTRA = Candidate("gpt-6.3-astra", "medium", 16000, 240.0)
_BRIEFS = (
    BriefSpec("fluid_mechanics", "bernoulli_principle", "standard"),
    BriefSpec("macroeconomics", "gdp_components", "intro"),
)
_REPLIES = {
    "cold_solution": {
        "solution": "Worked steps.",
        "answer_value": "0.03169",
        "answer_unit": "m^3/s",
        "answer_expression": None,
        "conclusion": "Done.",
    },
}


class _Models:
    """Answers any call by its schema. ``full`` bills each one at its worst case."""

    def __init__(self, *, full: bool = False, timeout_on: str | None = None) -> None:
        self.full = full
        self.timeout_on = timeout_on
        self.sent: list[dict[str, Any]] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.sent.append(kwargs)
        name = kwargs["response_format"]["json_schema"]["name"]
        if name == self.timeout_on:
            raise APITimeoutError()
        if name == "authored_problem":
            reply = _reply(fixture_draft("numeric"))
        else:
            reply = _reply(_REPLIES.get(name, {}))
        if self.full:
            reply.usage = SimpleNamespace(
                prompt_tokens=30_000, completion_tokens=kwargs["max_completion_tokens"]
            )
        return reply

    def writer_calls(self) -> list[tuple[str, str]]:
        """(model, concept) of each problem written, in order."""
        return [
            (call["model"], json.loads(call["messages"][1]["content"])["concept"]["slug"])
            for call in self.sent
            if call["response_format"]["json_schema"]["name"] == "authored_problem"
        ]


def _spent(results: list[dict[str, Any]]) -> Decimal:
    return sum(
        (Decimal(charge["cost_usd"]) for result in results for charge in result["charges"]),
        Decimal(0),
    )


def test_first_four_briefs_span_three_subjects_and_one_has_no_equations() -> None:
    """An early stop still says something."""
    assert len(COMPARISON_BRIEFS) == len(set(COMPARISON_BRIEFS)) == 10
    first = COMPARISON_BRIEFS[:4]
    assert len({spec.subject for spec in first}) == 3
    entry_types = [
        {
            step["entry_type"]
            for example in load_packaged_brief(*spec).examples
            for step in example["reference_solution"]
        }
        for spec in first
    ]
    assert any("equation" not in found for found in entry_types)


def test_every_packaged_brief_loads_from_the_files_alone() -> None:
    for spec in (*COMPARISON_BRIEFS, *SMOKE_BRIEFS):
        brief = load_packaged_brief(*spec)
        assert brief.concept_slug == spec.concept
        assert brief.canonical_symbols and 1 <= len(brief.examples) <= 3
        # Examples of the asked difficulty come first, where the files have one.
        matching = [e["difficulty"] == spec.difficulty for e in brief.examples]
        assert matching == sorted(matching, reverse=True)
        assert {e.problem_text for e in brief.existing} >= {
            example["problem_text"] for example in brief.examples
        }


def test_smoke_briefs_are_not_in_the_comparison() -> None:
    """The prompt is not tuned on the problems the models are compared on."""
    assert len(SMOKE_BRIEFS) == 2
    assert not set(SMOKE_BRIEFS) & set(COMPARISON_BRIEFS)


async def test_both_candidates_get_the_same_briefs(tmp_path: Path) -> None:
    client = _Models()

    results = await run_comparison(
        (_SOL, _ASTRA), _BRIEFS, max_usd=Decimal(100), out=tmp_path / "out.jsonl", client=client
    )

    assert client.writer_calls() == [
        (model, spec.concept) for spec in _BRIEFS for model in (_SOL.model, _ASTRA.model)
    ]
    assert [(r["model"], r["concept"]) for r in results] == client.writer_calls()
    # Only the writer differs: the checks keep their pins.
    assert {
        call["model"]
        for call in client.sent
        if call["response_format"]["json_schema"]["name"] != "authored_problem"
    } == {models.STAGE_CALLS["cold_solve"][0]}
    assert results[0]["status"] == "passed"
    assert results[0]["writer_reply"] and results[0]["cold_reply"]


@pytest.mark.parametrize(
    "candidate",
    [
        Candidate("gpt-6.3-astra", "high", 16000, 240.0),
        Candidate("unknown-model", "low", 16000, 240.0),
    ],
)
async def test_candidate_above_the_ceiling_is_refused(candidate: Candidate, tmp_path: Path) -> None:
    client = _Models()
    pinned = dict(models.STAGE_CALLS)

    with pytest.raises(ValueError, match="ceiling"):
        await run_comparison(
            (_SOL, candidate),
            _BRIEFS,
            max_usd=Decimal(100),
            out=tmp_path / "out.jsonl",
            client=client,
        )

    assert client.sent == [] and models.STAGE_CALLS == pinned


def test_pins_are_restored_after_an_error() -> None:
    pinned = dict(models.STAGE_CALLS)

    with pytest.raises(RuntimeError), writer_row(_ASTRA):
        assert models.STAGE_CALLS["problem_writer"] == (
            "gpt-6.3-astra",
            "medium",
            16000,
            240.0,
        )
        raise RuntimeError("stopped")

    assert models.STAGE_CALLS == pinned


@pytest.mark.parametrize("max_usd", ["0.3", "0.9", "1.5", "2.5", "4", "7"])
async def test_no_call_starts_that_could_pass_the_budget(max_usd: str, tmp_path: Path) -> None:
    client = _Models(full=True)
    out = tmp_path / "out.jsonl"

    results = await run_comparison(
        (_SOL, _ASTRA), _BRIEFS, max_usd=Decimal(max_usd), out=out, client=client
    )

    assert _spent(results) <= Decimal(max_usd)
    assert results[-1]["status"] == "unfinished" or len(results) == 4
    # A rerun on the same file has no more money than the first run.
    again = await run_comparison(
        (_SOL, _ASTRA), _BRIEFS, max_usd=Decimal(max_usd), out=out, client=client
    )
    assert _spent(again) <= Decimal(max_usd)


async def test_a_problem_stopped_by_the_budget_keeps_its_charges(tmp_path: Path) -> None:
    client = _Models(full=True)

    results = await run_comparison(
        (_SOL,), _BRIEFS, max_usd=Decimal("0.4"), out=tmp_path / "out.jsonl", client=client
    )

    assert [(r["status"], r["reason"]) for r in results] == [("unfinished", "budget")]
    assert [c["purpose"] for c in results[0]["charges"]] == ["problem_writer"]


async def test_rerun_skips_finished_problems_and_counts_their_spend(tmp_path: Path) -> None:
    out = tmp_path / "out.jsonl"
    lost = _Models(timeout_on="cold_solution")
    first = await run_comparison((_SOL,), _BRIEFS[:1], max_usd=Decimal(100), out=out, client=lost)
    assert [(r["status"], r["reason"]) for r in first] == [("unfinished", "timeout")]

    second = await run_comparison(
        (_SOL,), _BRIEFS[:1], max_usd=Decimal(100), out=out, client=_Models()
    )
    assert [r["status"] for r in second] == ["unfinished", "passed"]
    spent = _spent(second)

    idle = _Models()
    third = await run_comparison((_SOL,), _BRIEFS, max_usd=spent, out=out, client=idle)

    assert idle.sent == []
    assert [r["status"] for r in third] == ["unfinished", "passed", "unfinished"]
    assert _spent(third) == spent


def _result(
    candidate: Candidate,
    spec: BriefSpec,
    status: str,
    *,
    cost: str = "0.10",
    writers: int = 1,
    check: str | None = None,
) -> dict[str, Any]:
    charge = {
        "purpose": "problem_writer",
        "model": candidate.model,
        "tokens_in": 1000,
        "tokens_out": 2000,
        "cost_usd": cost,
        "latency_ms": 1000,
        "error_kind": None,
    }
    return {
        "candidate": candidate.label,
        "model": candidate.model,
        "subject": spec.subject,
        "concept": spec.concept,
        "difficulty": spec.difficulty,
        "status": status,
        "check": check,
        "reason": "no reference equation could be checked" if check else None,
        "seconds": 12.0,
        "charges": [charge] * writers,
        "writer_reply": json.dumps(fixture_draft("numeric")),
        "cold_reply": None,
    }


def test_partial_run_compares_only_briefs_both_finished() -> None:
    first, second = _BRIEFS
    results = [
        _result(_SOL, first, "passed"),
        _result(_ASTRA, first, "passed", cost="0.40"),
        _result(_SOL, second, "passed"),
        _result(_ASTRA, second, "unfinished", cost="0.05"),
    ]

    report = render_report(results, briefs=_BRIEFS)

    assert "1 of 2 briefs were finished by both" in report
    assert "| gpt-6.2-sol high | 1/1 |" in report
    # Money spent on a problem that stopped still shows in the spend per model.
    assert "gpt-6.3-astra: 0.4500 USD" in report


def test_report_shows_pass_share_and_cost_per_passing_problem() -> None:
    first, second = _BRIEFS
    results = [
        _result(_SOL, first, "passed", writers=2),
        _result(_SOL, second, "discarded", check="numbers"),
    ]

    report = render_report(results, briefs=_BRIEFS)

    # 0.30 USD over two problems, one of which passed.
    assert "| gpt-6.2-sol high | 1/2 | 1 | 1500 / 3000 | 0.1500 | 0.3000 | 12 |" in report
    assert "numbers: no reference equation could be checked" in report
    text = fixture_draft("numeric")["problem_text"]
    assert text in report and compare.answer_of(fixture_draft("numeric")) in report
