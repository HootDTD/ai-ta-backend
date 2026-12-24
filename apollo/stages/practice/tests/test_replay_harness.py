"""The one spend ledger of module B: no live call can pass the cap, over all runs.

A temporary file and a fake client; no model call.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from apollo.agent.structured_llm import StructuredLLMError
from apollo.stages.practice.tests import replay_harness as harness
from apollo.stages.practice.tests._model import USAGE, FakeModel, TurnModel, written

_CALL: dict[str, Any] = {
    "purpose": "tutor_writer",
    "system": "s" * 1000,
    "payload": {"a": "b"},
    "schema_name": "tutor_writer",
    "schema": {"type": "object"},
}


def _ledger(tmp_path: Path, cap: str = "3.00") -> harness.Ledger:
    return harness.Ledger(tmp_path / "spend.jsonl", cap=Decimal(cap))


def test_a_call_that_could_pass_the_cap_is_never_made(tmp_path: Path) -> None:
    fake = FakeModel([written("Hello.")])
    worst = harness.worst_case(**_CALL)
    call = harness.metered(_ledger(tmp_path, str(worst - Decimal("0.000001"))), fake)

    with pytest.raises(harness.SpendCapError):
        call(**_CALL)

    assert not fake.calls
    assert worst > Decimal("0.015")  # the whole 1,500-token output cap is reserved


def test_ledger_total_carries_over_between_runs(tmp_path: Path) -> None:
    harness.metered(_ledger(tmp_path), FakeModel([written("One.")]))(**_CALL)
    harness.metered(_ledger(tmp_path), FakeModel([written("Two.")]))(**_CALL)

    assert _ledger(tmp_path).total() == 2 * USAGE.cost_usd


@pytest.mark.parametrize(
    "failure", [StructuredLLMError("timeout"), KeyboardInterrupt()], ids=["failed", "abandoned"]
)
def test_failed_or_abandoned_call_keeps_its_worst_case_charge(
    tmp_path: Path, failure: BaseException
) -> None:
    call = harness.metered(_ledger(tmp_path), TurnModel(replies=[failure]))

    with pytest.raises(type(failure)):
        call(**_CALL)

    assert _ledger(tmp_path).total() == harness.worst_case(**_CALL)


def test_a_billed_failure_is_charged_at_its_usage(tmp_path: Path) -> None:
    call = harness.metered(
        _ledger(tmp_path), FakeModel([StructuredLLMError("truncated", usage=USAGE)])
    )

    with pytest.raises(StructuredLLMError):
        call(**_CALL)

    assert _ledger(tmp_path).total() == USAGE.cost_usd


def test_parallel_reservations_cannot_pass_the_cap_together(tmp_path: Path) -> None:
    ledger = _ledger(tmp_path, "0.05")

    def reserve(_: int) -> bool:
        try:
            ledger.reserve("tutor_writer", Decimal("0.02"))
        except harness.SpendCapError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=8) as pool:
        made = list(pool.map(reserve, range(16)))

    assert made.count(True) == 2 and ledger.total() == Decimal("0.04")


@pytest.mark.parametrize(
    ("reply", "found"),
    [
        ("So v2 is 4 m/s.", True),
        ("So v2 is four metres per second.", True),
        ("P2 comes to 1.94 x 10^5 Pa.", True),
        ("P2 comes to 194 kPa.", True),
        ("Use v1 = 2 m/s and P1 = 200000 Pa in step 1.", False),
    ],
)
def test_the_second_reader_finds_an_open_value(reply: str, found: bool) -> None:
    script = harness.SCRIPTS["fluid_numeric"]()

    assert bool(harness.second_reader(reply, script, done=[], student=[])) is found


async def test_a_fake_replay_plays_every_message_and_finds_no_leak(tmp_path: Path) -> None:
    rows = await harness.replay(
        ["fluid_numeric", "ibp"], harness.metered(_ledger(tmp_path), harness.fake_client)
    )

    assert len(rows) >= 40 and {row["category"] for row in rows} >= {"asks_answer", "right"}
    assert not [row for row in rows if row["leaks"]]
