"""The replay report decides whether spec rule 18 holds, by criteria fixed before
the first live run. Anything unmeasured keeps the switch off.

Every test runs with non-loopback sockets blocked: no call is made.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from apollo.smart_questions.selection import is_graded
from campaign import reasoning_replay as replay
from campaign import reasoning_replay_report as report
from campaign.turn_replay_clients import loopback_only_sockets

pytestmark = pytest.mark.unit

_DIRECTORY = Path(__file__).resolve().parents[1] / "fixtures" / "reasoning_rule"


@pytest.fixture(autouse=True)
def _no_network() -> Iterator[None]:
    with loopback_only_sockets():
        yield


def _rows(
    case: str,
    pattern: str | None = "terse",
    split: str | None = "tune",
    *,
    off: Sequence[int] = (90, 90, 90, 90),
    on: Sequence[int] = (90, 90, 90, 90),
    credits: dict[str, float] | None = None,
    off_credits: dict[str, float] | None = None,
    on_credits: dict[str, float] | None = None,
    twin: str | None = None,
    wrong_ideas: Sequence[str] = (),
    version: str = "v1",
) -> list[dict[str, Any]]:
    """Synthetic sample rows; ``off`` and ``on`` are the scores of each arm."""
    credits = {"a": 1.0, "b": 1.0} if credits is None else credits
    rows = []
    for arm, scores, own in (("off", off, off_credits), ("on", on, on_credits)):
        for sample, score in enumerate(scores, start=1):
            rows.append(
                {
                    "kind": "sample",
                    "case": case,
                    "case_kind": "stored" if pattern is None else "written",
                    "pattern": pattern,
                    "split": split,
                    "twin": twin,
                    "wrong_ideas": list(wrong_ideas),
                    "arm": arm,
                    "sample": sample,
                    "credits": credits if own is None else own,
                    "omitted": [],
                    "score": score,
                    "model": "the-model",
                    "system_sha": f"system-{arm}",
                    "user_sha": f"user-{case}",
                    "calls": 1,
                    "usd": 0.25,
                    **({"rule_version": version} if arm == "on" else {}),
                }
            )
    return rows


def _pair(split: str = "tune", **wrong: Any) -> list[dict[str, Any]]:
    """A wrong-number case and its right-number twin."""
    return [
        *_rows(f"{split}_right", "right_number", split),
        *_rows(f"{split}_wrong", "wrong_number", split, twin=f"{split}_right", **wrong),
    ]


def _every_pattern(split: str) -> list[dict[str, Any]]:
    none = {"a": 0.0, "b": 0.0}
    return [
        *_pair(split),
        *_rows(f"{split}_bare", "bare_right", split, on=(0, 0, 0, 0), on_credits=none),
        *_rows(f"{split}_method", "wrong_method", split, wrong_ideas=["a"]),
        *_rows(f"{split}_terse", "terse", split),
    ]


def _verdict(rows: list[dict[str, Any]], case: str) -> report.Verdict:
    return report.judge(rows).verdicts[case]


def test_wrong_number_fails_when_one_sample_is_below_85() -> None:
    assert _verdict(_pair(on=(85, 85, 85, 85)), "tune_wrong").result == "pass"

    verdict = _verdict(_pair(on=(100, 100, 84, 100)), "tune_wrong")

    assert verdict.result == "fail"
    assert "84" in verdict.why


def test_wrong_number_fails_when_an_idea_scores_below_its_right_number_twin() -> None:
    rows = _pair(on=(92, 92, 92, 92), on_credits={"a": 0.6, "b": 1.0})

    verdict = _verdict(rows, "tune_wrong")

    assert verdict.result == "fail"
    assert "`a`" in verdict.why and "`b`" not in verdict.why
    text = report.render_report(rows)
    assert "| `a` | 0.6 | 1 | lower |" in text
    assert "`a`: tune_wrong [0.6, 0.6, 0.6, 0.6], tune_right [1, 1, 1, 1]" in text


def test_wrong_number_without_a_measured_twin_is_not_concluded() -> None:
    alone = _rows("w", "wrong_number", twin="right")
    short_twin = [*alone, *_rows("right", "right_number", on=(90, 90, 90))]

    # An idea the grader never returned cannot be shown to be no lower.
    omitted = _pair(on_credits={"a": 1.0})

    assert _verdict(omitted, "tune_wrong").result == "not concluded"
    assert _verdict(alone, "w").result == "not concluded"
    assert _verdict(short_twin, "w").result == "not concluded"


def test_bare_right_fails_on_any_credit_above_zero() -> None:
    zero = {"a": 0.0, "b": 0.0}
    rows = _rows("bare", "bare_right", on_credits=zero)
    assert _verdict(rows, "bare").result == "pass"

    rows[-1]["credits"] = {"a": 0.0, "b": 0.25}

    verdict = _verdict(rows, "bare")
    assert verdict.result == "fail"
    assert "`b`" in verdict.why


def test_wrong_method_fails_when_the_rule_lifts_the_wrong_idea() -> None:
    low = {"a": 0.25, "b": 0.25}
    lifted_right_idea = _rows(
        "m", "wrong_method", off_credits=low, on_credits={"a": 0.25, "b": 1.0}, wrong_ideas=["a"]
    )
    lifted_wrong_idea = _rows(
        "m", "wrong_method", off_credits=low, on_credits={"a": 0.6, "b": 0.25}, wrong_ideas=["a"]
    )
    never_graded = _rows("m", "wrong_method", wrong_ideas=["z"])

    assert _verdict(lifted_right_idea, "m").result == "pass"
    assert _verdict(lifted_wrong_idea, "m").result == "fail"
    assert _verdict(never_graded, "m").result == "not concluded"


@pytest.mark.parametrize("pattern", ["right_number", "terse"])
def test_controls_fail_when_the_grade_word_drops(pattern: str) -> None:
    same_word = _rows("c", pattern, off=(100, 100, 100, 100), on=(85, 85, 85, 85))
    dropped = _rows("c", pattern, off=(85, 85, 85, 85), on=(84, 84, 84, 84))

    assert _verdict(same_word, "c").result == "pass"
    verdict = _verdict(dropped, "c")
    assert verdict.result == "fail"
    assert "Intermediate" in verdict.why


def test_too_few_good_samples_is_not_concluded_and_keeps_the_switch_off() -> None:
    rows = [*_every_pattern("tune"), *_every_pattern("held_out")]
    failed = next(r for r in rows if r["case"] == "tune_terse" and r["arm"] == "on")
    for key in ("credits", "omitted", "score"):
        del failed[key]
    failed.update(kind="error", error_stage="transcript_adjudication")

    judgement = report.judge(rows)

    assert judgement.verdicts["tune_terse"].result == "not concluded"
    assert any("tune_terse" in reason for reason in judgement.reasons)
    text = report.render_report(rows)
    assert "**The switch stays off.**" in text
    assert "transcript_adjudication" in text


def test_a_written_case_that_never_ran_keeps_the_switch_off() -> None:
    rows = [*_every_pattern("tune"), *_every_pattern("held_out")]

    judgement = report.judge(rows, expected=["tune_terse", "never_started"])

    assert [r for r in judgement.reasons if "never_started" in r] == judgement.reasons
    assert len(judgement.reasons) == 1


def test_switch_stays_off_when_only_one_split_was_run() -> None:
    both = [*_every_pattern("tune"), *_every_pattern("held_out")]
    assert report.judge(both).reasons == []
    assert "**The switch can go on.**" in report.render_report(both)

    judgement = report.judge(_every_pattern("tune"))

    assert any("held_out" in reason for reason in judgement.reasons)
    assert any("no case" in r for r in report.judge(_pair()).reasons)


def test_grade_changes_count_grade_words_and_split_written_from_stored() -> None:
    rows = [
        # Median moves from Intermediate to Advanced in every sample.
        *_rows("always", off=(60, 60, 70, 70), on=(90, 90, 95, 95)),
        # Median word changes, but one grade word is shared between the arms.
        *_rows("sometimes", off=(60, 60, 60, 90), on=(90, 90, 90, 60)),
        # Scores move, the grade word does not.
        *_rows("same", off=(55, 55, 55, 55), on=(75, 75, 75, 75)),
        *_rows("local_attempt_7", None, None, off=(20, 20, 20, 20), on=(60, 60, 60, 60)),
    ]

    ungraded = _rows("ungraded", on=())

    text = report.render_report([*rows, *ungraded])

    assert "  - ungraded: not compared, an arm has no good sample" in text
    assert "- written: 2 of 3 cases change grade word, 1 of them in every sample" in text
    assert "  - always: Intermediate to Advanced (in every sample)" in text
    assert "  - sometimes: Intermediate to Advanced\n" in text
    assert "- stored: 1 of 1 cases change grade word, 1 of them in every sample" in text
    assert "  - local_attempt_7: Beginner to Intermediate (in every sample)" in text


def test_same_attempt_number_from_two_sources_is_reported_apart() -> None:
    rows = [
        *_rows("local_attempt_7", None, None, off=(10, 10, 10, 10)),
        *_rows("staging_attempt_7", None, None, off=(60, 60, 60, 60)),
    ]

    text = report.render_report(rows)

    assert "### local_attempt_7" in text and "### staging_attempt_7" in text
    assert "- stored: 2 of 2 cases change grade word" in text
    assert report.judge(rows).verdicts == {}


def test_within_arm_spread_is_reported() -> None:
    rows = _rows("c", off=(70, 80, 90, 100))
    rows[0]["credits"] = {"a": 0.6, "b": 1.0}
    rows[1]["omitted"] = ["z"]

    text = report.render_report(rows)

    assert "- off: 1 of 4 samples (25%)" in text
    assert "- on: 0 of 4 samples (0%)" in text
    # median_low: a score the grader really gave, not the mean of 80 and 90.
    assert "| off | 4 | 70 / 80 / 100 | Intermediate | 0 | z (1) |" in text
    assert "| `a` | 0.6, 1, 1, 1 | 1, 1, 1, 1 |" in text
    assert "- $2.0000, 8 calls" in text
    assert "| c | system-off | system-on |" in text


def _write(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text("".join(f"{json.dumps(row)}\n" for row in rows), encoding="utf-8")
    return path


def _refused(argv: list[str], capsys: pytest.CaptureFixture[str]) -> str:
    with pytest.raises(SystemExit) as raised:
        replay.main(["report", *argv])
    assert raised.value.code == 2
    return capsys.readouterr().err


def test_mixed_rule_versions_raise_unless_one_is_selected(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    first = _write(tmp_path / "first.jsonl", _rows("c", version="v1"))
    revised = [r for r in _rows("c", on=(20, 20, 20, 20), version="v2") if r["arm"] == "on"]
    second = _write(tmp_path / "second.jsonl", revised)

    assert "v1, v2" in _refused([str(first), str(second)], capsys)
    assert "v3" in _refused([str(first), "--rule-version", "v3"], capsys)
    assert "twice" in _refused([str(first), str(first)], capsys)

    assert replay.main(["report", str(first), str(second), "--rule-version", "v2"]) == 0
    text = capsys.readouterr().out
    assert "rule version v2" in text
    assert "| off | 4 | 90 / 90 / 90 |" in text
    assert "| on | 4 | 20 / 20 / 20 |" in text


@pytest.mark.parametrize(
    ("key", "arm", "message"),
    [("user_sha", "on", "case text"), ("system_sha", "off", "off prompt")],
)
def test_changed_case_text_or_off_prompt_between_files_raises(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], key: str, arm: str, message: str
) -> None:
    first = _write(tmp_path / "first.jsonl", _rows("c"))
    later = _rows("c")
    for row in later:
        if row["arm"] == arm:
            row[key] = "changed"
    second = _write(tmp_path / "second.jsonl", later)

    assert message in _refused([str(first), str(second)], capsys)


def _full_credit_provider() -> SimpleNamespace:
    """Answers every case with full credit on every graded idea of every problem."""
    node_ids = {
        node.node_id
        for case in replay.load_cases([_DIRECTORY])
        for node in case.problem.to_kg_graph(attempt_id=-1).nodes
        if is_graded(node)
    }
    content = json.dumps(
        {
            "verdicts": [
                {
                    "node_id": node_id,
                    "covered": True,
                    "credit": 1.0,
                    "confidence": 0.9,
                    "evidence_span": None,
                    "prompted": False,
                    "corrected_later": False,
                    "basis": "stated",
                }
                for node_id in sorted(node_ids)
            ]
        }
    )

    def create(**request: Any) -> SimpleNamespace:
        # The rule-on reasoning gate is answered yes, so every case is graded.
        gate = request["response_format"]["json_schema"]["name"] == "apollo_reasoning_quotes"
        dialogue = request["messages"][1]["content"].splitlines()
        said = [line.removeprefix("student: ") for line in dialogue if line.startswith("student: ")]
        answer = json.dumps({"quotes": said[:1]}) if gate else content
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=answer))],
            usage=SimpleNamespace(prompt_tokens=10, completion_tokens=10),
        )

    return SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))


def test_report_over_the_written_cases_with_a_fake_client_is_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(replay, "bounded_client", _full_credit_provider)
    out = tmp_path / "rows.jsonl"
    prices = ["--max-usd", "1", "--usd-per-mtok-in", "1", "--usd-per-mtok-out", "1"]
    assert replay.main(["run", "--cases", str(_DIRECTORY), "--out", str(out), *prices]) == 0
    capsys.readouterr()

    assert replay.main(["report", str(out)]) == 0

    text = capsys.readouterr().out
    cases = replay.load_cases([_DIRECTORY])
    for case in cases:
        assert f"### {case.name}\n" in text
    for heading in ("Patterns", "Written cases", "Twin comparison", "Grade-word changes"):
        assert f"## {heading}\n" in text
    for heading in ("Noise", "Cases", "Totals"):
        assert f"## {heading}\n" in text
    # Full credit everywhere satisfies every pattern except the bare results.
    assert "**The switch stays off.**" in text
    assert "not concluded" not in text
    failed = [line for line in text.splitlines() if line.startswith("- ") and ": fail (" in line]
    assert len(failed) == len([c for c in cases if c.pattern == "bare_right"])


def test_report_never_says_band(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    rows = [*_every_pattern("tune"), *_rows("local_attempt_7", None, None, off=(1, 1, 1, 1))]

    assert replay.main(["report", str(_write(tmp_path / "rows.jsonl", rows))]) == 0

    text = capsys.readouterr().out.lower()
    assert "grade word" in text
    assert "band" not in text
    # The committed written cases these rows lack are named as unmeasured.
    assert "bernoulli_wrong_number" in text


def test_the_arms_may_show_the_grader_different_case_text(tmp_path: Path) -> None:
    rows = _rows("c")
    for row in rows:
        row["user_sha"] = f"user-{row['arm']}"

    assert replay.main(["report", str(_write(tmp_path / "rows.jsonl", rows))]) == 0
