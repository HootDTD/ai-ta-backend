"""Hoot's two model calls in a practice turn, and what code does around them (contracts 6.7).

The judge reads the message and compares it with the saved values; the writer words
a transition code has already made, and is sent nothing the judge wrote. The writer
is sent only what may be revealed, its draft is checked
by ``leak_checks``, and a draft that fails twice is replaced by a reply written
here. No SymPy, and no database.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, get_args

from apollo.agent.structured_llm import (
    LLMUsage,
    StructuredLLMError,
    StructuredResult,
    call_structured,
)
from apollo.stages.errors import TutorUnavailableError
from apollo.stages.model import WALKTHROUGH
from apollo.stages.practice.citations import SourceBundle, render_sources, source_note
from apollo.stages.practice.engine import (
    Ask,
    AskWhat,
    CheckVerdict,
    JudgeKind,
    JudgeResult,
    Readings,
    Said,
    Transition,
    verify_quotes,
)
from apollo.stages.practice.leak_checks import (
    LeakContext,
    check_draft,
    leak_context,
    scrub_script_text,
    states_open_value,
)
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tutor_prompt import JUDGE_SYSTEM, WRITER_SYSTEM
from apollo.stages.script_schema import (
    ProblemFacts,
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    StoredStep,
    StoredSymbolicCheck,
)

_LOG = logging.getLogger(__name__)

# A second draft is started only if this much of the turn's deadline is left.
REGENERATE_NEEDS_S = 20.0

_DECLINE = "I can only help with this problem and your course material."
_OUTCOME_LINES = {
    "shown": "Here is how this step is worked.",
    "hint": "Right. That step is done.",
    "own": "Right. That step is done.",
}
_CAUSE_LINES = {
    "sign": "Check the sign.",
    "units": "Check the units.",
    "wrong_input": "Check which values you put in.",
    "wrong_formula": "Check which relation you used.",
    "rounding": "Check where you rounded.",
    "other_step": "That looks like the result of a different step.",
}
_ASK_LINES: Mapping[AskWhat, str] = {
    "digits": "Send your value again with more digits.",
    "unit": "Say which unit your value is in.",
    "which_number": "Say which number is your answer.",
    "value": "Send the value you got.",
    "plain_form": "Write your expression in plain form, for example x^2 + 3*x.",
    "confirm": "Send your final value once more, as one number.",
    "explanation": "Say a little more about why.",
    "more": "You have part of it. Add what is missing.",
}


@dataclass(frozen=True)
class TurnContext:
    """What a turn's two calls work from, beside the transition."""

    script: StoredScript
    problem: ProblemFacts
    student_message: str = ""
    # ``{"role": "student" | "hoot", "text"}`` of the step in play, oldest first.
    history: Sequence[Mapping[str, str]] = ()
    sources: SourceBundle = SourceBundle()


@dataclass(frozen=True)
class TutorReply:
    content: str
    citations: list[dict[str, Any]]
    usage: dict[str, Any]
    fallback: bool


async def judge_message(
    turn: TurnContext,
    state: PracticeState,
    stage: int,
    readings: Readings,
    *,
    deadline: float,
    student_row: dict[str, Any] | None = None,
) -> tuple[JudgeResult, tuple[LLMUsage, ...]]:
    """What the message says, with every quote checked, and what the call cost."""
    try:
        result = await _call(
            "tutor_judge",
            JUDGE_SYSTEM,
            _judge_payload(turn, state, stage, readings),
            _object(_JUDGE_FIELDS[stage](turn.script, state, readings)),
            deadline,
        )
    except (StructuredLLMError, TimeoutError) as exc:
        raise TutorUnavailableError(student_message=student_row) from exc
    judged = verify_quotes(JudgeResult.model_validate(result.data), turn.student_message)
    _LOG.info(
        "apollo_practice_judge stage=%s kind=%s idea=%s stated=%s",
        stage,
        judged.kind,
        len(judged.idea),
        len(judged.stated),
    )
    return judged, (result.usage,)


async def write_reply(
    transition: Transition,
    turn: TurnContext,
    *,
    deadline: float,
    usage: Sequence[LLMUsage] = (),
    student_row: dict[str, Any] | None = None,
    on_draft: Callable[[], None] = lambda: None,
) -> TutorReply:
    """Hoot's reply for ``transition``. ``usage`` is what the turn has spent so far,
    and ``on_draft`` is called as each draft arrives, before it is checked.

    ``deadline`` is a ``time.monotonic`` value. A first call that fails raises
    ``TutorUnavailableError``; every later problem ends in the code-written reply.
    """
    spent = list(usage)
    if transition.kind == "decline":
        return TutorReply(decline_reply(), [], usage_totals(spent), False)
    payload = build_writer_payload(transition, turn)
    offered = tuple(turn.sources.by_id())
    schema = _writer_schema(offered)
    leaks = _leak_context(
        turn, transition.state, transition.stage, writer_text=_writer_text(payload)
    )
    violations: list[str] = []
    for draft in (1, 2):
        if draft == 2:
            if deadline - time.monotonic() < REGENERATE_NEEDS_S:
                break
            payload = {**payload, "violation": violations}
        try:
            result = await _call("tutor_writer", WRITER_SYSTEM, payload, schema, deadline)
        except (StructuredLLMError, TimeoutError) as exc:
            if draft == 1:
                raise TutorUnavailableError(student_message=student_row) from exc
            if isinstance(exc, StructuredLLMError) and exc.usage:
                spent.append(exc.usage)
            break
        spent.append(result.usage)
        on_draft()
        text = result.data["reply"]
        content, chips = render_sources(text, result.data.get("cited", []), turn.sources)
        violations = check_draft(
            text, chips, leaks, transition.stage, offered, result.data["gives_next_step"]
        )
        if not violations:
            return TutorReply(content, chips, usage_totals(spent), False)
    step = _step_in_play(transition)
    _LOG.error("tutor_leak_check_failed step=%s checks=%s", step, violations)
    return TutorReply(fallback_reply(transition, turn), [], usage_totals(spent), True)


def usage_totals(usage: Sequence[LLMUsage]) -> dict[str, Any]:
    """The turn's calls summed, as stored on the reply row."""
    return {
        "calls": len(usage),
        "tokens_in": sum(call.tokens_in for call in usage),
        "tokens_in_cached": sum(call.tokens_in_cached for call in usage),
        "tokens_out": sum(call.tokens_out for call in usage),
        "tokens_reasoning": sum(call.tokens_reasoning for call in usage),
        "cost_usd": str(sum((call.cost_usd for call in usage), Decimal(0))),
        "latency_ms": sum(call.latency_ms for call in usage),
    }


async def _call(
    purpose: str,
    system: str,
    payload: Mapping[str, Any],
    schema: Mapping[str, Any],
    deadline: float,
) -> StructuredResult:
    """One model call in a thread, cut off at the turn's deadline."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(
                call_structured,
                purpose=purpose,
                system=system,
                payload=payload,
                schema_name=purpose,
                schema=schema,
            ),
            left,
        )
    except TimeoutError:
        # The thread runs on and the call is still billed.
        _LOG.warning("apollo_practice_call_abandoned purpose=%s after_s=%.1f", purpose, left)
        raise


# --- the writer's payload ----------------------------------------------------------


def build_writer_payload(transition: Transition, turn: TurnContext) -> dict[str, Any]:
    """The one user message of the writer call: only what may be revealed."""
    return _PAYLOADS[transition.stage](transition, turn)


def _walkthrough_payload(transition: Transition, turn: TurnContext) -> dict[str, Any]:
    state, script = transition.state, turn.script
    leaks = _leak_context(turn, state, transition.stage)

    def clean(text: str) -> str | None:
        return scrub_script_text(text, leaks)

    position = _step_in_play(transition)
    opening = transition.kind == "open"
    closed = not opening and bool(transition.closed_steps)
    step = _step_fields(turn, position, transition.say_mistake, clean)
    if closed:
        step |= _revealed(state, script, position, clean)
    just_closed = transition.closed_steps[:1] if closed else ()
    return _present(
        {
            "stage": "walkthrough",
            "turn": transition.kind,
            "miss": transition.miss,
            "problem": turn.problem.problem_text,
            "route": clean(script.route) if opening else None,
            "closed_steps": [
                _closed_line(state, done, clean)
                for done in state.done_steps
                if done not in just_closed
            ],
            "step": step,
            "verdicts": [_verdict(script.steps[position], v, clean) for v in transition.verdicts],
            "asks": [_ask(script.steps[position], ask) for ask in transition.asks],
            "next_step": _step_fields(turn, transition.entered_step, transition.say_mistake, clean)
            if closed and transition.entered_step is not None
            else None,
            "problem_finished": transition.completes,
            "history": [dict(line) for line in turn.history],
            "sources": [
                {"id": source_id, "text": snippet.text}
                for source_id, snippet in turn.sources.by_id().items()
            ],
            "student_message": turn.student_message,
        }
    )


_PAYLOADS: Mapping[int, Callable[[Transition, TurnContext], dict[str, Any]]] = {
    WALKTHROUGH: _walkthrough_payload
}


def _present(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value is not None}


def _step_in_play(transition: Transition) -> int:
    """The step this turn is about: the one just answered, or the one just opened."""
    if transition.kind == "open":
        position = transition.entered_step
    elif transition.closed_steps:
        position = transition.closed_steps[0]
    else:
        position = transition.state.current
    assert position is not None
    return position


def _step_fields(
    turn: TurnContext,
    position: int,
    say_mistake: int | None,
    clean: Callable[[str], str | None],
) -> dict[str, Any]:
    step = turn.script.steps[position]
    return _present(
        {
            "number": position + 1,
            "name": clean(step.name),
            "instruction": clean(step.instruction),
            "formula": _present(
                {
                    "name": clean(step.formula.name),
                    "display": clean(step.formula.display) if step.formula.display else None,
                }
            ),
            "inputs": [
                _present(
                    {
                        "symbol": item.symbol,
                        "value": item.value,
                        "unit": item.unit,
                        "source": clean(source_note(item, turn.sources.snippets)),
                    }
                )
                for item in step.inputs
            ],
            "why": clean(step.why),
            "usual_mistake": clean(step.usual_mistake) if say_mistake == position else None,
        }
    )


def _revealed(
    state: PracticeState,
    script: StoredScript,
    position: int,
    clean: Callable[[str], str | None],
) -> dict[str, Any]:
    """What may be shown of a step the turn closed."""
    results = []
    expected_text = []
    for check in script.steps[position].checks:
        if isinstance(check, StoredIdeaCheck):
            expected_text.append(clean(check.expected_text))
        elif isinstance(check, StoredNumericCheck):
            results.append(
                _present(
                    {
                        "symbol": check.symbol,
                        "expected_value": check.expected_value,
                        "unit": check.unit,
                        "worked_line": clean(check.worked_line),
                    }
                )
            )
        else:
            results.append(
                _present({"symbol": check.symbol, "worked_line": clean(check.worked_line)})
            )
    return _present(
        {
            "closed_as": state.steps[position].outcome,
            "results": results or None,
            "expected_text": [text for text in expected_text if text] or None,
        }
    )


def _closed_line(state: PracticeState, position: int, clean: Callable[[str], str | None]) -> str:
    how = "shown by Hoot" if state.steps[position].outcome == "shown" else "done by the student"
    name = clean(state.step_names[position])
    return f"Step {position + 1}{f' ({name})' if name else ''}: {how}"


def _about(step: StoredStep, check_index: int) -> str:
    check = step.checks[check_index]
    return "explanation" if isinstance(check, StoredIdeaCheck) else check.symbol


def _unit_wanted(step: StoredStep, check_index: int) -> str | None:
    check = step.checks[check_index]
    return check.unit if isinstance(check, StoredNumericCheck) else None


def _ask(step: StoredStep, ask: Ask) -> dict[str, Any]:
    return _present(
        {
            "ask_for": ask.what,
            "about": _about(step, ask.check),
            "unit": _unit_wanted(step, ask.check),
        }
    )


def _verdict(
    step: StoredStep, verdict: CheckVerdict, clean: Callable[[str], str | None]
) -> dict[str, Any]:
    check = step.checks[verdict.check]
    numeric = isinstance(check, StoredNumericCheck)
    missing = None
    # A partly right explanation is told which listed part to draw out.
    if isinstance(check, StoredIdeaCheck) and verdict.outcome == "partly":
        texts = (part.text for part in check.accept if part.id == verdict.part)
        missing = next((clean(text) for text in texts), None)
    return _present(
        {
            "about": _about(step, verdict.check),
            "outcome": verdict.outcome,
            "cause": verdict.cause,
            "part": verdict.part if numeric else None,
            "missing_part": missing,
            "carried_from": list(verdict.carried) or None,
        }
    )


def _writer_schema(offered: Sequence[str]) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if offered:  # an empty enum is likely to be refused by the API
        fields["cited"] = _array({"type": "string", "enum": list(offered)})
    fields["gives_next_step"] = {"type": "boolean"}
    fields["reply"] = {"type": "string"}
    return _object(fields)


def _object(properties: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "type": "object",
        "properties": dict(properties),
        "required": list(properties),
        "additionalProperties": False,
    }


def _array(items: Mapping[str, Any]) -> dict[str, Any]:
    return {"type": "array", "items": dict(items)}


def _leak_context(
    turn: TurnContext, state: PracticeState, stage: int, *, writer_text: str = ""
) -> LeakContext:
    said = [line["text"] for line in turn.history if line["role"] == "student"]
    return leak_context(
        turn.script,
        state,
        stage=stage,
        problem=turn.problem,
        student_text="\n".join([*said, turn.student_message]),
        writer_text=writer_text,
    )


def _writer_text(payload: Mapping[str, Any]) -> str:
    """The plain text the writer is sent, without what the student typed."""

    def strings(value: Any) -> list[str]:
        if isinstance(value, str):
            return [value]
        if isinstance(value, Mapping):
            value = list(value.values())
        if isinstance(value, list):
            return [text for item in value for text in strings(item)]
        return []

    own = {key: value for key, value in payload.items() if key != "student_message"}
    own["history"] = [line for line in payload["history"] if line["role"] != "student"]
    own["verdicts"] = [
        {key: value for key, value in verdict.items() if key != "missing_part"}
        for verdict in payload["verdicts"]
    ]
    return "\n".join(strings(own))


# --- the judge's payload and schema --------------------------------------------------


def _open_checks(
    script: StoredScript, state: PracticeState, readings: Readings
) -> tuple[list[int], list[int], list[int]]:
    """The current step's open (numeric, idea, unreadable symbolic) check indexes."""
    assert state.current is not None
    met = state.steps[state.current].met
    checks = script.steps[state.current].checks
    open_ = [(index, check) for index, check in enumerate(checks) if index not in met]
    return (
        [i for i, check in open_ if isinstance(check, StoredNumericCheck)],
        [i for i, check in open_ if isinstance(check, StoredIdeaCheck)],
        [
            i
            for i, check in open_
            if isinstance(check, StoredSymbolicCheck) and readings.symbolic.get(i) == "unreadable"
        ],
    )


def _walkthrough_judge_fields(
    script: StoredScript, state: PracticeState, readings: Readings
) -> dict[str, Any]:
    numeric, idea, symbolic = _open_checks(script, state, readings)
    fields: dict[str, Any] = {"kind": {"type": "string", "enum": list(get_args(JudgeKind))}}
    if idea or symbolic:
        assert state.current is not None
        checks = script.steps[state.current].checks
        parts: list[str] = []
        for index in idea:
            check = checks[index]
            assert isinstance(check, StoredIdeaCheck)
            parts += [part.id for part in check.accept if part.id not in parts]
        missing: dict[str, Any] = {"type": "null"}
        if parts:
            missing = {"anyOf": [{"type": "string", "enum": parts}, missing]}
        fields["idea"] = _array(
            _object(
                {
                    "check": {"type": "integer", "enum": sorted(idea + symbolic)},
                    "verdict": {"type": "string", "enum": ["right", "partly", "wrong"]},
                    "missing_part": missing,
                    "evidence_quote": {"type": "string"},
                }
            )
        )
    if numeric:
        fields["stated"] = _array(
            _object(
                {
                    "check": {"type": "integer", "enum": numeric},
                    "number": {"type": "string"},
                    "unit": {"type": "string"},
                    "quote": {"type": "string"},
                    "verdict": {"type": "string", "enum": list(get_args(Said))},
                }
            )
        )
    return fields


_JUDGE_FIELDS: Mapping[int, Callable[[StoredScript, PracticeState, Readings], dict[str, Any]]] = {
    WALKTHROUGH: _walkthrough_judge_fields
}


def _saved(step: StoredStep, check_index: int) -> dict[str, Any]:
    check = step.checks[check_index]
    assert isinstance(check, StoredNumericCheck)
    return _present(
        {
            "check": check_index,
            "symbol": check.symbol,
            "saved_value": check.expected_value,
            "unit": check.unit,
        }
    )


def _judge_payload(
    turn: TurnContext, state: PracticeState, stage: int, readings: Readings
) -> dict[str, Any]:
    """The criteria, with the saved value and unit of each open numeric check."""
    assert state.current is not None
    step = turn.script.steps[state.current]
    numeric, idea, symbolic = _open_checks(turn.script, state, readings)
    leaks = _leak_context(turn, state, stage)

    def clean(text: str) -> str | None:
        return scrub_script_text(text, leaks)

    ideas = []
    for index in idea:
        check = step.checks[index]
        assert isinstance(check, StoredIdeaCheck)
        ideas.append(
            _present(
                {
                    "check": index,
                    "expected_text": clean(check.expected_text),
                    "accept": [
                        {"id": part.id, "text": text}
                        for part in check.accept
                        if (text := clean(part.text))
                    ],
                }
            )
        )
    symbolics = []
    for index in symbolic:
        check = step.checks[index]
        assert isinstance(check, StoredSymbolicCheck)
        symbolics.append(
            {
                "check": index,
                "symbol": check.symbol,
                "relation": check.verify.kind,
                "of": check.verify.of,
                "variable": check.variable,
                "up_to_constant": check.up_to_constant,
            }
        )
    return {
        "problem": turn.problem.problem_text,
        "step": _present({"name": clean(step.name), "instruction": clean(step.instruction)}),
        "numeric_checks": [_saved(step, index) for index in numeric],
        "idea_checks": ideas,
        "symbolic_checks": symbolics,
        "history": [dict(line) for line in turn.history],
        "student_message": turn.student_message,
    }


# --- replies written by code -----------------------------------------------------------


def decline_reply() -> str:
    return _DECLINE


def fallback_reply(transition: Transition, turn: TurnContext) -> str:
    """The status, the ask or the instruction, and the usual mistake, from stored text."""
    state, script = transition.state, turn.script
    leaks = _leak_context(turn, state, transition.stage)

    def clean(text: str) -> str | None:
        return None if states_open_value(text, leaks) else text

    position = _step_in_play(transition)
    opening = transition.kind == "open"
    closed = not opening and bool(transition.closed_steps)
    lines: list[str | None] = []
    if opening:
        lines.append(clean(script.route))
    elif closed:
        outcome = state.steps[position].outcome or "own"
        lines.append(_OUTCOME_LINES[outcome])
        if outcome == "shown":
            lines += [
                clean(
                    check.expected_text if isinstance(check, StoredIdeaCheck) else check.worked_line
                )
                for check in script.steps[position].checks
            ]
    elif transition.kind == "question":
        lines.append("I can't answer that just now.")
    elif transition.miss:
        lines.append("Not quite yet.")
        lines += sorted(
            {_CAUSE_LINES[v.cause] for v in transition.verdicts if v.cause in _CAUSE_LINES}
        )
    for ask in transition.asks:
        unit = _unit_wanted(script.steps[position], ask.check)
        lines.append(_ASK_LINES[ask.what] + (f" Give it in {unit}." if unit else ""))

    if opening or closed:
        shown = transition.entered_step
    else:
        shown = None if transition.asks else position
    if shown is not None:
        step = script.steps[shown]
        name, formula = clean(step.name), clean(step.formula.name)
        display = step.formula.display and clean(step.formula.display)
        lines.append(f"**{name}**" if name else None)
        lines.append(clean(step.instruction))
        if formula:
            lines.append(f"Use: {formula}" + (f", ${display}$" if display else ""))
        if transition.say_mistake == shown and (mistake := clean(step.usual_mistake)):
            lines.append(f"A common mistake: {mistake}")
    if transition.completes:
        lines.append("That was the last step. Your recap is ready.")
    return "\n\n".join(line for line in lines if line)
