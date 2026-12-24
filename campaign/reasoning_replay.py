"""Live replay of the at-Done grader with the "grade on reasoning" rule off and on.

It measures what the rule changes: the real adjudicator builds the real prompt
for each case in both arms, and the served score is computed from its verdicts.
It reads case files only and never opens a database. ``report`` turns row files
into markdown with the pass criteria and calls no model.

IT COSTS MONEY: every sample is at least one model call. ``--max-usd`` and both
prices are required, and rows go to a file outside the repository because a
stored case makes them student data.

    python -m campaign.reasoning_replay run --cases PATH --out FILE \\
        --max-usd N --usd-per-mtok-in N --usd-per-mtok-out N
    python -m campaign.reasoning_replay report FILE [FILE ...] [--rule-version V]
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any, NamedTuple, cast
from unittest.mock import patch

from apollo.agent._llm import bounded_client
from apollo.errors import CoverageGradingError
from apollo.handlers.done import _probed_node_ids, _tally_context
from apollo.ontology import KGGraph
from apollo.overseer import transcript_coverage
from apollo.overseer.coverage_contract import CoverageVerdict
from apollo.overseer.rubric import score_to_band
from apollo.overseer.topic_score import TopicScoreResult, compute_centrality, compute_topic_score
from apollo.schemas.problem import Problem
from apollo.smart_questions.selection import is_graded
from campaign.reasoning_replay_report import ARMS, PATTERNS, SPLITS, load_rows, render_report
from campaign.transcript_replay import fixture_paths, ledger_rows
from campaign.turn_replay_clients import ReplayClient

_LOG = logging.getLogger(__name__)
_ROOT = Path(__file__).resolve().parents[1]
_SUBJECTS = _ROOT / "apollo" / "subjects"
_WRITTEN_CASES = _ROOT / "campaign" / "fixtures" / "reasoning_rule"
_ROLES = frozenset({"student", "apollo", "system"})
_DEFAULT_SAMPLES = 4
_EXIT_BUDGET_STOP = 3


def score_coverage(
    *,
    graph: KGGraph,
    coverage: CoverageVerdict,
    evidence_spans: dict[str, str],
    rows: Sequence[Any] | None,
) -> tuple[TopicScoreResult, frozenset[str] | None]:
    """The served score for one adjudication, plus the ledger scope it used.

    Its own copy of the scoring step in ``transcript_replay.grade_replay``; a
    test pins the two against each other.
    """
    asked_node_ids = None if rows is None else _probed_node_ids(rows)
    topic_score = compute_topic_score(
        coverage=cast(dict, coverage),
        reference_nodes=graph.nodes,
        centrality=compute_centrality(graph),
        evidence_spans=evidence_spans,
        asked_node_ids=asked_node_ids,
    )
    return topic_score, asked_node_ids


# --------------------------------------------------------------------------- #
# Cases                                                                        #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class ReplayCase:
    name: str
    kind: str
    pattern: str | None
    split: str | None
    twin: str | None
    problem: Problem
    transcript: tuple[tuple[str, str], ...]
    #: ``question_opportunities`` payload; ``None`` (no ledger) is not ``()``.
    ledger: tuple[dict[str, Any], ...] | None
    wrong_ideas: tuple[str, ...]


def _graded_ids(graph: KGGraph) -> list[str]:
    return [node.node_id for node in graph.nodes if is_graded(node)]


def _case_problem(payload: dict[str, Any]) -> Problem:
    if payload.get("problem") is not None:
        return Problem.model_validate(payload["problem"])
    if not payload.get("problem_path"):
        raise ValueError("needs problem or problem_path")
    path = (_ROOT / payload["problem_path"]).resolve()
    if not path.is_relative_to(_SUBJECTS):
        raise ValueError("problem_path must be inside apollo/subjects")
    return Problem.model_validate(json.loads(path.read_text(encoding="utf-8")))


def _parse_case(payload: dict[str, Any]) -> ReplayCase:
    if payload.get("case_version") != 1:
        raise ValueError(f"unsupported case_version {payload.get('case_version')!r}")
    kind, pattern, split = payload.get("kind"), payload.get("pattern"), payload.get("split")
    if kind not in ("written", "stored"):
        raise ValueError(f"unknown kind {kind!r}")
    if pattern is not None and pattern not in PATTERNS:
        raise ValueError(f"unknown pattern {pattern!r}")
    if split is not None and split not in SPLITS:
        raise ValueError(f"unknown split {split!r}")
    if kind == "written" and (pattern is None or split is None):
        raise ValueError("a written case needs a pattern and a split")
    transcript = tuple((m["role"], m["content"]) for m in payload["transcript"])
    if unknown := {role for role, _ in transcript} - _ROLES:
        raise ValueError(f"unknown role(s) {sorted(unknown)}")
    problem = _case_problem(payload)
    wrong_ideas = tuple(payload.get("wrong_ideas") or ())
    if ungraded := set(wrong_ideas) - set(_graded_ids(problem.to_kg_graph(attempt_id=-1))):
        raise ValueError(f"wrong_ideas not graded ideas: {sorted(ungraded)}")
    ledger = payload.get("question_opportunities")
    ledger_rows(ledger)  # fail at load, not after money is spent
    return ReplayCase(
        name=payload["name"],
        kind=kind,
        pattern=pattern,
        split=split,
        twin=payload.get("twin"),
        problem=problem,
        transcript=transcript,
        ledger=None if ledger is None else tuple(ledger),
        wrong_ideas=wrong_ideas,
    )


def _payloads(path: Path) -> Iterator[tuple[str, str]]:
    """``(where, json text)`` for every case in a directory or a ``.jsonl`` file."""
    if path.suffix == ".jsonl":
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if line.strip():
                yield f"{path.name}:{number}", line
        return
    for file in fixture_paths(path):
        yield file.name, file.read_text(encoding="utf-8")


def _check_twin(case: ReplayCase, cases: dict[str, ReplayCase]) -> None:
    if case.twin is None:
        return
    twin = cases.get(case.twin)
    if case.pattern != "wrong_number":
        problem = "only a wrong_number case has a twin"
    elif twin is None:
        problem = f"twin {case.twin!r} is missing"
    elif twin.pattern != "right_number":
        problem = f"twin {case.twin!r} is not a right_number case"
    elif (twin.problem, twin.split) != (case.problem, case.split):
        problem = f"twin {case.twin!r} has another problem or split"
    else:
        return
    raise ValueError(f"case {case.name!r}: {problem}")


def load_cases(paths: Sequence[Path]) -> tuple[ReplayCase, ...]:
    """Every case under ``paths``, validated as a set (names and twins)."""
    cases: dict[str, ReplayCase] = {}
    for path in paths:
        for where, text in _payloads(path):
            name = where
            try:
                payload = json.loads(text)
                name = payload.get("name") or where
                case = _parse_case(payload)
                if case.name in cases:
                    raise ValueError("duplicate name")
            except (KeyError, TypeError, ValueError, OSError) as exc:
                raise ValueError(f"case {name!r}: {exc}") from exc
            cases[case.name] = case
    for case in cases.values():
        _check_twin(case, cases)
    return tuple(cases.values())


# --------------------------------------------------------------------------- #
# One metered sample                                                           #
# --------------------------------------------------------------------------- #


class Prices(NamedTuple):
    """US dollars per million tokens. Ignores the cached-input discount, so a
    cost computed from it is an upper bound."""

    input_usd_per_mtok: float
    output_usd_per_mtok: float

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        total = tokens_in * self.input_usd_per_mtok + tokens_out * self.output_usd_per_mtok
        return total / 1_000_000


class MeteredClient(ReplayClient):
    """The real client, keeping every request sent and the tokens billed."""

    def __init__(self, factory: Callable[[], Any] | None = None) -> None:
        super().__init__()
        self._factory = factory or bounded_client
        self._client: Any | None = None
        #: Unlike ``requests``, this keeps a request the provider failed on.
        self.sent: list[dict[str, Any]] = []
        self.tokens_in = 0
        self.tokens_out = 0

    def _respond(self, kwargs: dict[str, Any]) -> str:
        self.sent.append(kwargs)
        if self._client is None:
            self._client = self._factory()
        response = self._client.chat.completions.create(**kwargs)
        self.tokens_in += response.usage.prompt_tokens
        self.tokens_out += response.usage.completion_tokens
        return response.choices[0].message.content or "{}"


# ``asyncio.to_thread`` copies the context, so each sample's grader thread sees
# the client of its own sample even though the factory is patched once.
_CURRENT_CLIENT: ContextVar[MeteredClient] = ContextVar("reasoning_replay_client")
_ROUTE = _CURRENT_CLIENT.get


@contextmanager
def _routed_grader() -> Iterator[None]:
    """Point the grader's client factory at the running sample's client."""
    if transcript_coverage.bounded_client is _ROUTE:
        yield
        return
    with patch("apollo.overseer.transcript_coverage.bounded_client", _ROUTE):
        yield


def _sha(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


async def run_sample(
    case: ReplayCase,
    *,
    reasoning_rule: bool,
    sample: int,
    client: MeteredClient,
    prices: Prices,
) -> dict[str, Any]:
    """Grade ``case`` once and return its row. No transcript text goes into it."""
    graph = case.problem.to_kg_graph(attempt_id=-1)
    rows = ledger_rows(case.ledger)
    result: dict[str, Any]
    token = _CURRENT_CLIENT.set(client)
    started = time.monotonic()
    try:
        with _routed_grader():
            coverage, spans = await transcript_coverage.compute_transcript_coverage_with_spans(
                case.transcript,
                graph,
                case.problem,
                tally_context=None if rows is None else _tally_context(rows),
                reasoning_rule=reasoning_rule,
            )
    except CoverageGradingError as exc:
        _LOG.warning("reasoning_replay_grading_failed case=%s error=%s", case.name, exc)
        result = {"kind": "error", "error_stage": exc.stage}
    else:
        score, _ = score_coverage(graph=graph, coverage=coverage, evidence_spans=spans, rows=rows)
        credits = {topic.canonical_key: topic.credit for topic in score.topics}
        result = {
            "kind": "sample",
            "credits": credits,
            "omitted": [node_id for node_id in _graded_ids(graph) if node_id not in credits],
            "basis": coverage["basis"],
            "score": score.score,
            "grade_word": score_to_band(score.score).capitalize(),
        }
    finally:
        _CURRENT_CLIENT.reset(token)
    request = client.sent[0]
    system, user = (message["content"] for message in request["messages"])
    return {
        **result,
        "case": case.name,
        "case_kind": case.kind,
        "pattern": case.pattern,
        "split": case.split,
        "twin": case.twin,
        "wrong_ideas": list(case.wrong_ideas),
        "arm": "on" if reasoning_rule else "off",
        "sample": sample,
        **({"rule_version": transcript_coverage.REASONING_RULE_VERSION} if reasoning_rule else {}),
        "model": request["model"],
        "system_sha": _sha(system),
        "user_sha": _sha(user),
        "calls": len(client.sent),
        "tokens_in": client.tokens_in,
        "tokens_out": client.tokens_out,
        "usd": prices.cost(client.tokens_in, client.tokens_out),
        "latency_s": round(time.monotonic() - started, 3),
    }


# --------------------------------------------------------------------------- #
# The run                                                                      #
# --------------------------------------------------------------------------- #


@dataclass(frozen=True)
class RunOutcome:
    spent_usd: float
    #: True when the budget left at least one sample unstarted.
    stopped: bool


async def run_cases(
    cases: Sequence[ReplayCase],
    *,
    arms: Sequence[str],
    samples: int,
    concurrency: int,
    max_usd: float,
    prices: Prices,
    on_row: Callable[[dict[str, Any]], None],
    client_factory: Callable[[], Any] | None = None,
) -> RunOutcome:
    """Case by case, every arm of a sample together.

    The budget is checked before a sample's first arm only, so a stop leaves the
    arms balanced and the finished cases complete.
    """
    limit = asyncio.Semaphore(concurrency)
    begun: set[tuple[str, int]] = set()
    spent = 0.0
    stopped = False

    async def one(case: ReplayCase, sample: int, arm: str) -> None:
        nonlocal spent, stopped
        async with limit:
            if (case.name, sample) not in begun:
                if spent >= max_usd:
                    stopped = True
                    return
                begun.add((case.name, sample))
            row = await run_sample(
                case,
                reasoning_rule=arm == "on",
                sample=sample,
                client=MeteredClient(client_factory),
                prices=prices,
            )
            spent += row["usd"]
            _LOG.info(
                "reasoning_replay case=%s arm=%s sample=%s score=%s usd=%.4f spent=%.4f",
                case.name,
                arm,
                sample,
                row.get("score", "error"),
                row["usd"],
                spent,
            )
            on_row(row)

    with _routed_grader():
        for case in cases:
            await asyncio.gather(
                *(one(case, sample, arm) for sample in range(1, samples + 1) for arm in arms)
            )
    return RunOutcome(spent_usd=spent, stopped=stopped)


# --------------------------------------------------------------------------- #
# CLI                                                                          #
# --------------------------------------------------------------------------- #


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m campaign.reasoning_replay")
    commands = parser.add_subparsers(dest="command", required=True)
    run = commands.add_parser("run", help="grade the cases with the rule off and on (costs money)")
    run.add_argument("--cases", type=Path, action="append", required=True)
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--max-usd", type=float, required=True)
    run.add_argument("--usd-per-mtok-in", type=float, required=True)
    run.add_argument("--usd-per-mtok-out", type=float, required=True)
    run.add_argument("--samples", type=int, default=_DEFAULT_SAMPLES)
    run.add_argument("--concurrency", type=int, default=6)
    run.add_argument("--split", choices=SPLITS)
    run.add_argument("--case", action="append", help="only these case names")
    run.add_argument("--arm", action="append", choices=ARMS)
    run.add_argument("--allow-single-draw", action="store_true")
    report = commands.add_parser("report", help="print the report over row files (free)")
    report.add_argument("files", type=Path, nargs="+")
    report.add_argument("--rule-version", help="keep only the on rows of this version")
    return parser


def _report(parser: argparse.ArgumentParser, args: argparse.Namespace) -> int:
    try:
        rows = load_rows(args.files, args.rule_version)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    written = [case.name for case in load_cases([_WRITTEN_CASES])]
    print(render_report(rows, expected=written), end="")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    if args.command == "report":
        return _report(parser, args)
    out = args.out.resolve()
    if args.samples < 1 or args.concurrency < 1:
        parser.error("--samples and --concurrency must be at least 1")
    if args.samples < _DEFAULT_SAMPLES and not args.allow_single_draw:
        parser.error(f"fewer than {_DEFAULT_SAMPLES} samples needs --allow-single-draw")
    if out.is_relative_to(_ROOT):
        parser.error("--out is inside the repository; rows can be student data")
    if out.exists():
        parser.error(f"{out} already exists")
    try:
        cases = load_cases(args.cases)
    except ValueError as exc:
        parser.error(str(exc))
    if unknown := set(args.case or ()) - {case.name for case in cases}:
        parser.error(f"unknown case(s): {', '.join(sorted(unknown))}")
    selected = tuple(
        case
        for case in cases
        if (args.split is None or case.split == args.split)
        and (args.case is None or case.name in args.case)
    )
    if not selected:
        parser.error("no case matches --split and --case")

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    with out.open("x", encoding="utf-8") as sink:

        def write(row: dict[str, Any]) -> None:
            sink.write(json.dumps(row, sort_keys=True) + "\n")
            sink.flush()

        outcome = asyncio.run(
            run_cases(
                selected,
                arms=tuple(dict.fromkeys(args.arm or ARMS)),
                samples=args.samples,
                concurrency=args.concurrency,
                max_usd=args.max_usd,
                prices=Prices(args.usd_per_mtok_in, args.usd_per_mtok_out),
                on_row=write,
            )
        )
    if outcome.stopped:
        print("stopped on --max-usd before every sample ran")
    print(f"total spent: ${outcome.spent_usd:.4f}")
    return _EXIT_BUDGET_STOP if outcome.stopped else 0


if __name__ == "__main__":
    raise SystemExit(main())
