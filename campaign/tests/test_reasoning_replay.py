"""The live grader replay measures spec rule 18 with the real adjudicator.

Every test runs with non-loopback sockets blocked: the provider client is a fake,
so no call is made and nothing is spent.
"""

from __future__ import annotations

import ast
import asyncio
import json
import threading
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest

from apollo.handlers import done
from apollo.overseer import transcript_coverage
from apollo.overseer.transcript_coverage import (
    _REASONING_CREDIT_INSTRUCTION,
    REASONING_RULE_VERSION,
    build_system_prompt,
)
from apollo.schemas.problem import Problem
from apollo.smart_questions.selection import is_graded
from campaign import reasoning_replay as replay
from campaign.transcript_replay import grade_replay, ledger_rows
from campaign.turn_replay_clients import loopback_only_sockets

pytestmark = pytest.mark.unit

_ROOT = Path(__file__).resolve().parents[2]
_PROBLEM_PATH = "apollo/subjects/calculus_2/concepts/ratio_root_tests/problems/problem_01.json"
_PROBLEM = Problem.model_validate(json.loads((_ROOT / _PROBLEM_PATH).read_text(encoding="utf-8")))
_GRADED = [n.node_id for n in _PROBLEM.to_kg_graph(attempt_id=-1).nodes if is_graded(n)]
_QUOTE = "I divide the next term by this one and the limit is one half"
_PRICES = replay.Prices(2.0, 10.0)


@pytest.fixture(autouse=True)
def _no_network() -> Iterator[None]:
    with loopback_only_sockets():
        yield


_REAL_GATE = transcript_coverage._states_reasoning


@pytest.fixture(autouse=True)
def _gate_says_yes(monkeypatch: pytest.MonkeyPatch) -> None:
    """One request per sample: the harness's accounting, not the rule-on gate, is
    under test here."""

    async def states(*_args: Any, **_kwargs: Any) -> bool:
        return True

    monkeypatch.setattr(transcript_coverage, "_states_reasoning", states)


def _case_payload(name: str = "c1", **overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "case_version": 1,
        "name": name,
        "kind": "written",
        "pattern": "right_number",
        "split": "tune",
        "problem_path": _PROBLEM_PATH,
        "transcript": [
            {"role": "apollo", "content": "What do you do first?"},
            {"role": "student", "content": f"{_QUOTE} ({name})"},
        ],
    }
    payload.update(overrides)
    return {key: value for key, value in payload.items() if value is not None}


def _write_cases(directory: Path, *payloads: dict[str, Any]) -> Path:
    directory.mkdir(exist_ok=True)
    for index, payload in enumerate(payloads):
        (directory / f"{index:02}.json").write_text(json.dumps(payload), encoding="utf-8")
    return directory


def _load(tmp_path: Path, *payloads: dict[str, Any]) -> tuple[replay.ReplayCase, ...]:
    return replay.load_cases([_write_cases(tmp_path / "cases", *payloads)])


def _verdicts(credits: dict[str, float]) -> dict[str, Any]:
    return {
        "verdicts": [
            {
                "node_id": node_id,
                "covered": credit >= 0.5,
                "credit": credit,
                "confidence": 0.9,
                "evidence_span": _QUOTE if credit > 0 else None,
                "prompted": False,
                "corrected_later": False,
                "basis": "stated" if credit > 0 else "absent",
            }
            for node_id, credit in credits.items()
        ]
    }


class _Provider:
    """The provider client the metered client forwards to."""

    def __init__(
        self,
        respond: Callable[[dict[str, Any]], str] | None = None,
        usage: Callable[[dict[str, Any]], tuple[int, int]] = lambda _: (1000, 200),
    ) -> None:
        self.requests: list[dict[str, Any]] = []
        self._respond = respond or (lambda _: json.dumps(_verdicts(dict.fromkeys(_GRADED, 0.85))))
        self._usage = usage
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> SimpleNamespace:
        self.requests.append(kwargs)
        content = self._respond(kwargs)
        tokens_in, tokens_out = self._usage(kwargs)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=content))],
            usage=SimpleNamespace(prompt_tokens=tokens_in, completion_tokens=tokens_out),
        )


async def _sample(
    case: replay.ReplayCase, provider: _Provider, *, reasoning_rule: bool = False
) -> dict[str, Any]:
    return await replay.run_sample(
        case,
        reasoning_rule=reasoning_rule,
        sample=1,
        client=replay.MeteredClient(lambda: provider),
        prices=_PRICES,
    )


async def _run(
    cases: tuple[replay.ReplayCase, ...], provider: _Provider, **overrides: Any
) -> tuple[list[dict[str, Any]], replay.RunOutcome]:
    rows: list[dict[str, Any]] = []
    options: dict[str, Any] = {
        "arms": ("off", "on"),
        "samples": 1,
        "concurrency": 4,
        "max_usd": 100.0,
        "prices": _PRICES,
    }
    options.update(overrides)
    outcome = await replay.run_cases(
        cases, on_row=rows.append, client_factory=lambda: provider, **options
    )
    return rows, outcome


def _system(request: dict[str, Any]) -> str:
    return str(request["messages"][0]["content"])


def _user(request: dict[str, Any]) -> str:
    return str(request["messages"][1]["content"])


async def test_off_arm_sends_todays_prompt_and_on_arm_adds_only_the_rule(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())
    provider = _Provider()

    rows, _ = await _run((case,), provider, concurrency=1)

    off_request, on_request = provider.requests
    assert _system(off_request) == build_system_prompt(case.problem)
    assert _system(on_request) == _system(off_request) + _REASONING_CREDIT_INSTRUCTION
    off_row, on_row = rows
    assert (off_row["arm"], on_row["arm"]) == ("off", "on")
    assert off_row["user_sha"] == on_row["user_sha"]
    assert off_row["system_sha"] != on_row["system_sha"]
    assert "rule_version" not in off_row
    assert on_row["rule_version"] == REASONING_RULE_VERSION
    assert off_row["model"] == off_request["model"]


async def test_the_rule_on_gate_is_metered_with_its_sample(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(transcript_coverage, "_states_reasoning", _REAL_GATE)
    [case] = _load(tmp_path, _case_payload())

    def respond(request: dict[str, Any]) -> str:
        if request["response_format"]["json_schema"]["name"] == "apollo_reasoning_quotes":
            return json.dumps({"quotes": [_QUOTE]})
        return json.dumps(_verdicts(dict.fromkeys(_GRADED, 0.85)))

    row = await _sample(case, _Provider(respond), reasoning_rule=True)

    assert (row["calls"], row["tokens_in"], row["tokens_out"]) == (2, 2000, 400)


async def test_the_real_adjudicator_runs_and_only_the_client_is_replaced(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())
    provider = _Provider()
    adjudicate = transcript_coverage._call_adjudication
    factory = transcript_coverage.bounded_client

    with patch.object(transcript_coverage, "_call_adjudication", wraps=adjudicate) as spy:
        await _sample(case, provider)

    assert spy.call_count == 1
    [request] = provider.requests
    assert request["response_format"]["type"] == "json_schema"
    assert transcript_coverage.bounded_client is factory


@pytest.mark.parametrize("with_ledger", [False, True])
async def test_score_matches_grade_replay(tmp_path: Path, with_ledger: bool) -> None:
    credits = dict.fromkeys(_GRADED, 0.85)
    credits[_GRADED[0]] = 1.0
    credits[_GRADED[-1]] = 0.0
    output = _verdicts(credits)
    ledger = [
        {"reference_node_id": node_id, "state": "understood", "times_asked": 1, "evidence": []}
        for node_id in _GRADED[:-1]
    ]
    [case] = _load(tmp_path, _case_payload(question_opportunities=ledger if with_ledger else None))

    row = await _sample(case, _Provider(lambda _: json.dumps(output)))
    outcome = await grade_replay(
        problem=case.problem,
        transcript=case.transcript,
        adjudicator_output=output,
        rows=ledger_rows(ledger if with_ledger else None),
    )

    assert row["score"] == outcome.score
    assert row["credits"] == outcome.topic_credits
    # The unasked zero idea leaves the denominator only when there is a ledger.
    assert (row["score"] > 80) is with_ledger


async def test_concurrent_samples_keep_their_own_usage_and_prompts(tmp_path: Path) -> None:
    cases = _load(tmp_path, _case_payload("alpha"), _case_payload("beta-longer-name"))
    barrier = threading.Barrier(4, timeout=5)

    def respond(_: dict[str, Any]) -> str:
        barrier.wait()  # all four of one case's calls are in flight together
        return json.dumps(_verdicts(dict.fromkeys(_GRADED, 0.85)))

    provider = _Provider(respond, usage=lambda kw: (len(_system(kw)), len(_user(kw))))

    rows, _ = await _run(cases, provider, samples=2)

    assert len(rows) == 8
    sent = {
        (replay._sha(_system(kw)), replay._sha(_user(kw))): (len(_system(kw)), len(_user(kw)))
        for kw in provider.requests
    }
    assert len(sent) == 4
    for row in rows:
        assert (row["tokens_in"], row["tokens_out"]) == sent[(row["system_sha"], row["user_sha"])]
        assert row["calls"] == 1


async def test_budget_stop_starts_no_new_sample_and_keeps_finished_rows(tmp_path: Path) -> None:
    cases = _load(tmp_path, _case_payload("first"), _case_payload("second"))
    provider = _Provider(usage=lambda _: (500_000, 0))  # one dollar a call

    rows, outcome = await _run(cases, provider, samples=4, concurrency=1, max_usd=3.0)

    assert [(row["case"], row["sample"], row["arm"]) for row in rows] == [
        ("first", 1, "off"),
        ("first", 1, "on"),
        ("first", 2, "off"),
        ("first", 2, "on"),
    ]
    assert len(provider.requests) == 4
    assert outcome.stopped
    assert outcome.spent_usd == pytest.approx(4.0)


async def test_a_complete_run_reports_that_it_was_not_stopped(tmp_path: Path) -> None:
    _, outcome = await _run(_load(tmp_path, _case_payload()), _Provider())

    assert not outcome.stopped
    assert outcome.spent_usd == pytest.approx(2 * 0.004)


async def test_cost_is_tokens_times_the_given_prices(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())

    row = await _sample(case, _Provider(usage=lambda _: (3000, 700)))

    assert row["usd"] == pytest.approx(3000 * 2.0 / 1e6 + 700 * 10.0 / 1e6)


async def test_grading_failure_is_an_error_row_not_a_zero_score(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())

    row = await _sample(case, _Provider(lambda _: "not json"), reasoning_rule=True)

    assert row["kind"] == "error"
    assert row["error_stage"] == "transcript_adjudication"
    assert "score" not in row and "credits" not in row
    assert (row["case"], row["arm"], row["rule_version"]) == ("c1", "on", REASONING_RULE_VERSION)
    assert (row["tokens_in"], row["tokens_out"]) == (1000, 200)
    assert row["model"] and row["system_sha"] and row["user_sha"]


async def test_a_provider_outage_still_identifies_the_request(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())

    def outage(_: dict[str, Any]) -> str:
        raise RuntimeError("503")

    row = await _sample(case, _Provider(outage))

    assert row["kind"] == "error"
    assert (row["calls"], row["tokens_in"], row["usd"]) == (2, 0, 0.0)
    assert row["model"] and row["system_sha"] and row["user_sha"]


async def test_idea_without_a_verdict_is_listed_as_omitted(tmp_path: Path) -> None:
    [case] = _load(tmp_path, _case_payload())
    missing = _GRADED[-1]
    output = _verdicts(dict.fromkeys(_GRADED[:-1], 1.0))

    row = await _sample(case, _Provider(lambda _: json.dumps(output)))

    assert row["omitted"] == [missing]
    assert missing not in row["credits"]
    assert row["calls"] == 2
    assert (row["score"], row["grade_word"]) == (100, "Advanced")
    assert row["basis"] == dict.fromkeys(_GRADED[:-1], "stated")


async def test_rows_carry_no_transcript_text(tmp_path: Path) -> None:
    cases = _load(tmp_path, _case_payload())

    rows, _ = await _run(cases, _Provider())

    dumped = json.dumps(rows)
    assert _QUOTE not in dumped
    assert "What do you do first?" not in dumped


async def test_ledger_reaches_the_grader_and_the_scorer_as_in_done(tmp_path: Path) -> None:
    ledger = [
        {
            "reference_node_id": _GRADED[0],
            "state": "understood",
            "times_asked": 1,
            "evidence": [{"quote": _QUOTE}],
        }
    ]
    [case] = _load(tmp_path, _case_payload(question_opportunities=ledger))
    provider = _Provider(
        lambda _: json.dumps(_verdicts({**dict.fromkeys(_GRADED, 0.0), _GRADED[0]: 1.0}))
    )

    with patch.object(replay, "compute_topic_score", wraps=replay.compute_topic_score) as scorer:
        await _sample(case, provider)

    rows = ledger_rows(ledger)
    assert rows is not None
    [request] = provider.requests
    assert "LIVE TUTOR TALLY" in _user(request)
    assert json.dumps(done._tally_context(rows), ensure_ascii=False) in _user(request)
    assert scorer.call_args.kwargs["asked_node_ids"] == done._probed_node_ids(rows)

    [bare] = _load(tmp_path, _case_payload())
    await _sample(bare, provider)
    assert "LIVE TUTOR TALLY" not in _user(provider.requests[-1])


def _twins(**wrong: Any) -> list[dict[str, Any]]:
    right = _case_payload("right")
    return [right, _case_payload("wrong", pattern="wrong_number", twin="right", **wrong)]


_MALFORMED: dict[str, list[dict[str, Any]]] = {
    "version": [_case_payload(case_version=2)],
    "kind": [_case_payload(kind="recorded")],
    "split": [_case_payload(split="test")],
    "unknown pattern": [_case_payload(pattern="vague")],
    "unknown role": [_case_payload(transcript=[{"role": "teacher", "content": "x"}])],
    "written without pattern": [{**_case_payload(), "pattern": None}],
    "written without split": [{**_case_payload(), "split": None}],
    "duplicate name": [_case_payload(), _case_payload()],
    "ungraded wrong idea": [_case_payload(wrong_ideas=["ratio_test"])],
    "no problem": [_case_payload(problem_path="") | {"problem_path": None}],
    "problem outside subjects": [_case_payload(problem_path="apollo/subjects/../errors.py")],
    "twin on another pattern": [_case_payload("a"), _case_payload("b", twin="a")],
    "twin missing": [_case_payload(pattern="wrong_number", twin="nobody")],
    "twin not right_number": [
        _case_payload("right", pattern="terse"),
        _case_payload("wrong", pattern="wrong_number", twin="right"),
    ],
    "twin other split": _twins(split="held_out"),
    "twin other problem": _twins(
        problem_path=None,
        problem={**_PROBLEM.model_dump(mode="json"), "problem_text": "Another question."},
    ),
}


@pytest.mark.parametrize("payloads", _MALFORMED.values(), ids=_MALFORMED.keys())
def test_load_cases_rejects_a_malformed_case(
    tmp_path: Path, payloads: list[dict[str, Any]]
) -> None:
    directory = _write_cases(tmp_path / "cases", *payloads)
    name = payloads[-1]["name"]

    with pytest.raises(ValueError, match=f"case '{name}'"):
        replay.load_cases([directory])


def test_load_cases_accepts_a_twin_pair_and_an_inline_problem(tmp_path: Path) -> None:
    inline = _case_payload("inline", problem_path=None, problem=_PROBLEM.model_dump(mode="json"))
    inline.pop("problem_path", None)

    right, wrong, stored = _load(tmp_path, *_twins(), {**inline, "kind": "stored"})

    assert (wrong.twin, right.twin) == ("right", None)
    assert stored.problem == right.problem
    assert stored.ledger is None


def test_load_cases_reads_a_jsonl_file(tmp_path: Path) -> None:
    path = tmp_path / "stored.jsonl"
    stored = [
        _case_payload(name, kind="stored", pattern="", split="") | {"pattern": None, "split": None}
        for name in ("local_attempt_1", "local_attempt_2")
    ]
    path.write_text("".join(f"{json.dumps(case)}\n" for case in stored) + "\n", encoding="utf-8")

    cases = replay.load_cases([path])

    assert [(c.name, c.kind, c.pattern, c.split) for c in cases] == [
        ("local_attempt_1", "stored", None, None),
        ("local_attempt_2", "stored", None, None),
    ]


def test_same_attempt_number_from_two_sources_stays_two_cases(tmp_path: Path) -> None:
    local = _write_cases(tmp_path / "local", _case_payload("local_attempt_7"))
    staging = _write_cases(tmp_path / "staging", _case_payload("staging_attempt_7"))

    assert len(replay.load_cases([local, staging])) == 2
    with pytest.raises(ValueError, match="local_attempt_7"):
        replay.load_cases([local, local])


def _argv(cases: Path, out: Path, *extra: str) -> list[str]:
    return [
        "run",
        "--cases",
        str(cases),
        "--out",
        str(out),
        "--max-usd",
        "1",
        "--usd-per-mtok-in",
        "2",
        "--usd-per-mtok-out",
        "10",
        *extra,
    ]


def _written(out: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]


def test_case_filter_runs_only_the_named_cases_and_rejects_an_unknown_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = _write_cases(
        tmp_path / "cases",
        _case_payload("a"),
        _case_payload("b"),
        _case_payload("h", split="held_out"),
    )
    monkeypatch.setattr(replay, "bounded_client", _Provider)

    out = tmp_path / "rows.jsonl"
    assert replay.main(_argv(cases, out, "--case", "b", "--case", "h", "--split", "tune")) == 0
    rows = _written(out)
    assert {row["case"] for row in rows} == {"b"}
    assert sorted((row["arm"], row["sample"]) for row in rows) == [
        (arm, sample) for arm in ("off", "on") for sample in (1, 2, 3, 4)
    ]
    assert capsys.readouterr().out.splitlines()[-1] == "total spent: $0.0320"

    with pytest.raises(SystemExit):
        replay.main(_argv(cases, tmp_path / "other.jsonl", "--case", "nope"))
    assert "nope" in capsys.readouterr().err
    assert not (tmp_path / "other.jsonl").exists()


def test_cli_exits_3_on_a_budget_stop_and_runs_one_arm_on_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cases = _write_cases(tmp_path / "cases", _case_payload())
    monkeypatch.setattr(replay, "bounded_client", lambda: _Provider(usage=lambda _: (10**6, 0)))
    out = tmp_path / "rows.jsonl"

    code = replay.main(_argv(cases, out, "--arm", "on", "--concurrency", "1"))

    assert code == 3
    assert [row["arm"] for row in _written(out)] == ["on"]


def test_cli_refuses_fewer_than_four_samples_an_existing_file_and_a_path_in_the_repo(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    cases = _write_cases(tmp_path / "cases", _case_payload())
    monkeypatch.setattr(replay, "bounded_client", _Provider)
    existing = tmp_path / "old.jsonl"
    existing.write_text("paid for\n", encoding="utf-8")
    inside = _ROOT / "campaign" / "rows-must-not-exist.jsonl"
    refused: list[tuple[list[str], str]] = [
        (_argv(cases, tmp_path / "a.jsonl", "--samples", "3"), "--allow-single-draw"),
        (_argv(cases, existing), "already exists"),
        (_argv(cases, inside), "inside the repository"),
        (_argv(cases, tmp_path / "b.jsonl", "--concurrency", "0"), "at least 1"),
        (_argv(cases, tmp_path / "e.jsonl", "--cases", str(cases)), "duplicate name"),
        (_argv(cases, tmp_path / "c.jsonl", "--split", "held_out"), "no case"),
        (_argv(cases, tmp_path / "d.jsonl")[:5], "--max-usd"),
    ]

    for argv, message in refused:
        with pytest.raises(SystemExit) as raised:
            replay.main(argv)
        assert raised.value.code == 2
        assert message in capsys.readouterr().err
    assert existing.read_text(encoding="utf-8") == "paid for\n"
    assert not inside.exists()
    assert list(tmp_path.glob("?.jsonl")) == []

    single = tmp_path / "single.jsonl"
    assert replay.main(_argv(cases, single, "--samples", "1", "--allow-single-draw")) == 0
    assert len(_written(single)) == 2


def test_module_names_no_model_and_imports_no_banned_helper() -> None:
    banned = {
        "MODEL_PRICES",
        "cost_usd_for",
        "cheap_chat",
        "main_chat",
        "MeteredChat",
        "answer_reference_question",
        "check_question_relevance",
        "extract_and_filter_keywords",
        "parse_question",
        "solve_with_bundle",
        "format_answer",
        "check_problem_leak",
    }
    modules = sorted((_ROOT / "campaign").glob("reasoning_replay*.py"))
    assert modules
    for module in modules:
        nodes = list(ast.walk(ast.parse(module.read_text(encoding="utf-8"))))
        strings = [
            n.value for n in nodes if isinstance(n, ast.Constant) and isinstance(n.value, str)
        ]
        assert not [s for s in strings if "gpt-" in s.lower()], module.name
        names = {
            a.name.rsplit(".", 1)[-1]
            for n in nodes
            if isinstance(n, ast.ImportFrom | ast.Import)
            for a in n.names
        }
        names |= {n.attr for n in nodes if isinstance(n, ast.Attribute)}
        assert not names & banned, module.name


def test_the_client_patch_is_removed_after_a_run(tmp_path: Path) -> None:
    factory = transcript_coverage.bounded_client

    asyncio.run(_run(_load(tmp_path, _case_payload()), _Provider()))

    assert transcript_coverage.bounded_client is factory
