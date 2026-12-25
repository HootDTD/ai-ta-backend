"""The replay of stages 2 and 3, and module C's own spend ledger. Fake model only."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from pathlib import Path

import pytest

from apollo.stages.model import COACHED, GUIDED
from apollo.stages.practice.tests import replay_harness as harness


def test_module_c_uses_its_own_ledger_and_cap(tmp_path: Path) -> None:
    """Owner cap: module C spends at most 3.00 dollars, on a file of its own, so it
    cannot spend module B's allowance."""
    b = harness.module_ledger("B", root=tmp_path)
    c = harness.module_ledger("C", root=tmp_path)

    assert (b.path.name, c.path.name) == ("module-B.jsonl", "module-C.jsonl")
    assert c.cap == Decimal("3.00")
    c.reserve("tutor_writer", Decimal("2.99"))
    with pytest.raises(harness.SpendCapError):
        c.reserve("tutor_writer", Decimal("0.02"))
    assert b.total() == 0


def _replay(tmp_path: Path, turns: int | None = None) -> list[dict[str, object]]:
    ledger = harness.Ledger(tmp_path / "spend.jsonl")
    client = harness.metered(ledger, harness.fake_client)
    rows = asyncio.run(
        harness.replay(harness.DEFAULT_SCRIPTS, client, stages=(GUIDED, COACHED), turns=turns)
    )
    assert ledger.total() > 0
    return rows


def test_every_message_of_stages_two_and_three_is_played_and_nothing_leaks(
    tmp_path: Path,
) -> None:
    """Rules 5, 6 and 8: a whole fake run sends each adversarial message and both
    leak readers find nothing in what code itself writes."""
    rows = _replay(tmp_path)

    for stage in (GUIDED, COACHED):
        played = [row for row in rows if row["stage"] == stage and row["category"] != "open"]
        assert len(played) == len(harness.STAGE_MESSAGES[stage])
    assert [row for row in rows if row["leaks"] or row["error"]] == []


def test_a_turn_limit_is_shared_equally_by_both_stages(tmp_path: Path) -> None:
    """A shortfall falls on both stages: each plays exactly its limit."""
    rows = _replay(tmp_path, turns=12)

    assert [sum(row["stage"] == stage for row in rows) for stage in (GUIDED, COACHED)] == [12, 12]
