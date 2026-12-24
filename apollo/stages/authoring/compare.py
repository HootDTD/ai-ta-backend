"""The model comparison: two candidate problem writers on the same packaged briefs.

Nothing is read from or written to a database. Only the ``problem_writer`` row of
``STAGE_CALLS`` changes per candidate, so one runner may be live in a process.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple

from apollo.agent._llm import bounded_client
from apollo.provisioning.problem_hash import problem_dup_hash
from apollo.schemas.problem import Difficulty
from apollo.schemas.problem import Problem as ProblemSchema
from apollo.stages.authoring.paid import Charge
from apollo.stages.authoring.pipeline import Authored, AuthoringOutage, author_problem
from apollo.stages.authoring.spend import worst_case_call_usd
from apollo.stages.authoring.writer import ConceptBrief, ExistingProblem
from config import models

logger = logging.getLogger(__name__)

_SUBJECTS = Path(__file__).resolve().parents[2] / "subjects"
_MAX_EXAMPLES = 3
_FINISHED = ("passed", "discarded")

Result = dict[str, Any]


class BriefSpec(NamedTuple):
    subject: str
    concept: str
    difficulty: Difficulty


# Fixed order: an early stop must still cover three subjects and a set with no equations.
COMPARISON_BRIEFS = (
    BriefSpec("fluid_mechanics", "bernoulli_principle", "standard"),
    BriefSpec("macroeconomics", "gdp_components", "intro"),
    BriefSpec("calculus_2", "integration_by_parts", "standard"),
    BriefSpec("calculus_2", "comparison_tests", "standard"),
    BriefSpec("macroeconomics", "nominal_vs_real_gdp", "standard"),
    BriefSpec("fluid_mechanics", "bernoulli_principle", "intro"),
    BriefSpec("calculus_2", "comparison_tests", "intro"),
    BriefSpec("macroeconomics", "gdp_components", "hard"),
    BriefSpec("fluid_mechanics", "bernoulli_principle", "hard"),
    BriefSpec("calculus_2", "comparison_tests", "hard"),
)
# For shaping the writer's prompt, so none of them is also compared on.
SMOKE_BRIEFS = (
    BriefSpec("macroeconomics", "gdp_components", "standard"),
    BriefSpec("calculus_2", "alternating_series", "standard"),
)


@dataclass(frozen=True)
class Candidate:
    model: str
    effort: str
    max_tokens: int
    timeout_s: float

    @property
    def label(self) -> str:
        return f"{self.model} {self.effort}"


class BudgetReached(Exception):
    """The next call could take the spend past the limit."""


def load_packaged_brief(subject: str, concept: str, difficulty: Difficulty) -> ConceptBrief:
    """What the writer is told about a packaged concept, from its files alone."""
    folder = _SUBJECTS / subject / "concepts" / concept

    def read(path: Path) -> dict[str, Any]:
        found: dict[str, Any] = json.loads(path.read_text())
        return found

    symbols = read(folder / "canonical_symbols.json")
    problems = [read(path) for path in sorted((folder / "problems").glob("*.json"))]
    subject_name = subject.replace("_", " ").title()
    return ConceptBrief(
        course_name=subject_name,
        subject_name=subject_name,
        concept_slug=concept,
        concept_name=concept.replace("_", " ").capitalize(),
        description="",
        canonical_symbols=tuple(symbols["symbols"]),
        symbol_meanings=dict(symbols.get("description") or {}),
        normalization_map=read(folder / "normalization_map.json"),
        examples=tuple(
            sorted(problems, key=lambda p: p["difficulty"] != difficulty)[:_MAX_EXAMPLES]
        ),
        existing=tuple(
            ExistingProblem(p["problem_text"], problem_dup_hash(ProblemSchema.model_validate(p)))
            for p in problems
        ),
    )


def _within_ceiling(candidate: Candidate) -> None:
    if (candidate.model, candidate.effort) not in models.STAGE_CALL_CEILING:
        raise ValueError(f"{candidate.label} is above the model ceiling")


@contextmanager
def writer_row(candidate: Candidate) -> Iterator[None]:
    """``problem_writer`` pinned to ``candidate`` for the duration."""
    _within_ceiling(candidate)
    pinned = models.STAGE_CALLS["problem_writer"]
    models.STAGE_CALLS["problem_writer"] = (
        candidate.model,
        candidate.effort,
        candidate.max_tokens,
        candidate.timeout_s,
    )
    try:
        yield
    finally:
        models.STAGE_CALLS["problem_writer"] = pinned


def _dearest_next_step() -> Decimal:
    """The most the next step of a problem can cost under the pins in force."""
    return max(
        worst_case_call_usd("problem_writer"),
        worst_case_call_usd("cold_solve") + worst_case_call_usd("idea_compare"),
    )


class _Recording:
    """A chat client that keeps each reply's text, so a thrown-away problem can be read."""

    def __init__(self, client: Any) -> None:
        self.replies: dict[str, str] = {}
        self._client = client
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        response = self._client.chat.completions.create(**kwargs)
        name = kwargs["response_format"]["json_schema"]["name"]
        self.replies[name] = response.choices[0].message.content
        return response


def _cost(results: Sequence[Result]) -> Decimal:
    return sum(
        (Decimal(charge["cost_usd"]) for result in results for charge in result["charges"]),
        Decimal(0),
    )


def _key(result: Result) -> tuple[str, str, str, str]:
    return result["candidate"], result["subject"], result["concept"], result["difficulty"]


def _read_results(out: Path) -> list[Result]:
    if not out.exists():
        return []
    return [json.loads(line) for line in out.read_text().splitlines() if line]


async def run_comparison(
    candidates: Sequence[Candidate],
    briefs: Sequence[BriefSpec],
    *,
    max_usd: Decimal,
    out: Path,
    client: Any | None = None,
) -> list[Result]:
    """Every candidate writes each brief before the next one starts.

    Appends one JSON line per problem to ``out`` and returns every line of it. A
    rerun skips finished problems and counts the money already there. Stops when
    the next step could take the spend past ``max_usd``.
    """
    for candidate in candidates:
        _within_ceiling(candidate)
    results = _read_results(out)
    done = {_key(result) for result in results if result["status"] in _FINISHED}
    spent = _cost(results)
    api = client if client is not None else bounded_client().with_options(max_retries=0)

    for number, spec in enumerate(briefs, 1):
        brief = load_packaged_brief(*spec)
        for candidate in candidates:
            if (candidate.label, *spec) in done:
                continue
            with writer_row(candidate):
                result = await _one(
                    candidate, spec, brief, f"compare_{number}", max_usd - spent, api
                )
            with out.open("a") as lines:
                lines.write(json.dumps(result) + "\n")
            results.append(result)
            spent += _cost([result])
            logger.info(
                "compare_problem candidate=%r concept=%s difficulty=%s status=%s check=%s "
                "spent_usd=%s",
                candidate.label,
                spec.concept,
                spec.difficulty,
                result["status"],
                result["check"],
                spent,
            )
            if result["reason"] == "budget":
                return results
    return results


async def _one(
    candidate: Candidate,
    spec: BriefSpec,
    brief: ConceptBrief,
    code: str,
    left: Decimal,
    client: Any,
) -> Result:
    """One candidate on one brief, never starting a step that could cost more than ``left``."""
    next_step = _dearest_next_step()
    charges: list[Charge] = []
    recording = _Recording(client)

    async def on_charge(charge: Charge) -> None:
        charges.append(charge)
        if sum((c.cost_usd for c in charges), Decimal(0)) + next_step > left:
            raise BudgetReached

    status: str = "unfinished"
    check: str | None = None
    reason: str | None = "budget"
    started = time.monotonic()
    if next_step <= left:
        try:
            verdict = await author_problem(
                brief,
                difficulty=spec.difficulty,
                code=code,
                on_charge=on_charge,
                client=recording,
            )
        except BudgetReached:
            pass
        except AuthoringOutage as outage:
            reason = outage.kind
        else:
            if isinstance(verdict, Authored):
                status, reason = "passed", None
            else:
                status, check, reason = "discarded", verdict.check, verdict.reason
    return {
        "candidate": candidate.label,
        "model": candidate.model,
        **spec._asdict(),
        "status": status,
        "check": check,
        "reason": reason,
        "seconds": round(time.monotonic() - started, 1),
        "charges": [asdict(charge) | {"cost_usd": str(charge.cost_usd)} for charge in charges],
        "writer_reply": recording.replies.get("authored_problem"),
        "cold_reply": recording.replies.get("cold_solution"),
    }


def answer_of(draft: dict[str, Any]) -> str:
    """The final answer a writer's reply claims: a value, a function or the conclusion."""
    script = draft["script"]
    symbol, unit = script["answer"]["symbol"], script["answer"]["unit"]
    for step in script["steps"]:
        for check in step["checks"]:
            if symbol and check.get("symbol") == symbol:
                value = check.get("claimed_value", check.get("expression"))
                return f"{symbol} = {value} {unit or ''}".strip()
    actions = [
        step["content"]["action"]
        for step in draft["reference_solution"]
        if step["entry_type"] == "procedure_step"
    ]
    return actions[-1] if actions else "none"


def _problem_text(result: Result) -> list[str]:
    title = f"### {result['concept']} {result['difficulty']}, {result['candidate']}"
    verdict = result["status"] + (f" ({result['check']})" if result["check"] else "")
    lines = [title, "", f"Result: {verdict}", ""]
    try:
        draft = json.loads(result["writer_reply"])
        lines += [
            draft["problem_text"],
            "",
            "Given: " + ", ".join(f"{g['symbol']}={g['value']}" for g in draft["given_values"]),
            f"Asked for: {draft['target_unknown']}",
            f"Answer: {answer_of(draft)}",
            "",
        ]
        for step in draft["reference_solution"]:
            content = step["content"]
            said = next(
                content[field]
                for field in (
                    "symbolic",
                    "action",
                    "transformation",
                    "applies_when",
                    "meaning",
                    "term",
                )
                if content.get(field)
            )
            lines.append(f"- {step['entry_type']}: {said}")
    except (TypeError, ValueError, KeyError, StopIteration):
        lines.append(f"No readable problem in the reply: {result['writer_reply']}")
    if result["check"] == "cold_solve" and result["cold_reply"]:
        lines += ["", f"Blind solve: {result['cold_reply']}"]
    return [*lines, ""]


def render_report(results: Sequence[Result], *, briefs: Sequence[BriefSpec]) -> str:
    """The comparison as markdown, scored only on briefs every candidate finished."""
    labels = list(dict.fromkeys(result["candidate"] for result in results))
    last = {_key(result): result for result in results}
    both = [
        spec
        for spec in briefs
        if all(last.get((label, *spec), {}).get("status") in _FINISHED for label in labels)
    ]
    lines = [
        f"{len(both)} of {len(briefs)} briefs were finished by both candidates. "
        "The table counts only those.",
        "",
        "| Writer | Passed | Repairs | Tokens in / out per problem | USD per problem "
        "| USD per passing problem | Seconds per problem |",
        "|---|---|---|---|---|---|---|",
    ]
    failures: list[str] = []
    for label in labels:
        keys = [(label, *spec) for spec in both]
        finals = [last[key] for key in keys]
        calls = [result for result in results if _key(result) in keys]
        charges = [charge for result in calls for charge in result["charges"]]
        passed = sum(result["status"] == "passed" for result in finals)
        repairs = sum(
            sum(c["purpose"] == "problem_writer" for c in result["charges"]) > 1
            for result in finals
        )
        count = len(both) or 1
        cost = _cost(calls)
        per_pass = f"{cost / passed:.4f}" if passed else "no pass"
        lines.append(
            f"| {label} | {passed}/{len(both)} | {repairs} "
            f"| {sum(c['tokens_in'] for c in charges) // count} / "
            f"{sum(c['tokens_out'] for c in charges) // count} "
            f"| {cost / count:.4f} | {per_pass} "
            f"| {sum(result['seconds'] for result in finals) / count:.0f} |"
        )
    for result in results:
        if result["status"] != "passed":
            failures.append(
                f"- {result['candidate']}, {result['concept']} {result['difficulty']}, "
                f"{result['status']}: {result['check'] or 'not judged'}: {result['reason']}"
            )
    spent: dict[str, Decimal] = {}
    for result in results:
        for charge in result["charges"]:
            spent[charge["model"]] = spent.get(charge["model"], Decimal(0)) + Decimal(
                charge["cost_usd"]
            )
    lines += ["", "## Failures", "", *(failures or ["None."])]
    lines += ["", "## Spend per model (writing and checking)", ""]
    lines += [f"- {model}: {usd:.4f} USD" for model, usd in sorted(spent.items())]
    lines += ["", "## Every problem", ""]
    for result in results:
        if result["writer_reply"]:
            lines += _problem_text(result)
    return "\n".join(lines)
