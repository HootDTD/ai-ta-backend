"""Hoot's two model calls in a practice turn, and what code does around them (contracts 6.7).

The judge reads the message and compares it with the saved values; the writer words
a transition code has already made, and is sent nothing the judge wrote. The writer
is sent only what may be revealed, its draft is checked
by ``leak_checks`` and, at Guided and Coached, ``draft_check``; a draft that fails
twice is replaced by a reply written here. No SymPy, and no database.
"""

from __future__ import annotations

import asyncio
import functools
import logging
import re
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import Any, get_args

from apollo.agent.structured_llm import (
    LLMUsage,
    StructuredLLMError,
    StructuredResult,
    call_structured,
)
from apollo.stages.errors import TutorUnavailableError
from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice.citations import SourceBundle, render_sources, source_note
from apollo.stages.practice.coached import open_checks
from apollo.stages.practice.draft_check import check_withheld
from apollo.stages.practice.engine import (
    Ask,
    AskWhat,
    CheckVerdict,
    JudgeKind,
    JudgeResult,
    PlanVerdict,
    Readings,
    Said,
    Transition,
    verify_quotes,
)
from apollo.stages.practice.leak_checks import (
    LeakContext,
    check_draft,
    leak_context,
    names_withheld,
    places_a_given,
    scrub_for_student,
    scrub_script_text,
    states_open_value,
)
from apollo.stages.practice.state import PracticeState
from apollo.stages.practice.tutor_prompt import (
    COACHED_JUDGE_SYSTEM,
    COACHED_WRITER_SYSTEM,
    GUIDED_JUDGE_SYSTEM,
    GUIDED_WRITER_SYSTEM,
    JUDGE_SYSTEM,
    WRITER_SYSTEM,
)
from apollo.stages.rounding import format_value
from apollo.stages.script_schema import (
    ProblemFacts,
    StoredCheck,
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    StoredStep,
    StoredSymbolicCheck,
)
from indexing.text_sanitization import storable_text

_LOG = logging.getLogger(__name__)

# A second draft is started only if this much of the turn's deadline is left.
REGENERATE_NEEDS_S = 20.0
# Coached has no step in play to cut the history at.
COACHED_HISTORY = 8

_WRITER_SYSTEMS: Mapping[int, str] = {
    WALKTHROUGH: WRITER_SYSTEM,
    GUIDED: GUIDED_WRITER_SYSTEM,
    COACHED: COACHED_WRITER_SYSTEM,
}
_JUDGE_SYSTEMS: Mapping[int, str] = {
    WALKTHROUGH: JUDGE_SYSTEM,
    GUIDED: GUIDED_JUDGE_SYSTEM,
    COACHED: COACHED_JUDGE_SYSTEM,
}

_DECLINE = "I can only help with this problem and your course material."
_COACHED_OPENING = "How will you approach this problem? Tell me your plan before you start."
_UNVERIFIABLE = "I can't check this step on your route; I'll check your final answer"
_CHOOSE = "Choose the relation and the inputs, say why, and compute."
_EXPLAIN = "Explain this step in your own words, and say why."
_HINT_OFFER = "Use the hint button when you want a hint."
_WRONG_VALUE = "A value you gave is not right."
_PLAN_ASK = "Tell me your plan for reaching the answer."
_REASON_OWED = (
    "Your result for this step is accepted. Only the reason is missing: "
    "say why that relation and those numbers apply."
)
_REASONS_OWED = (
    "Your results are accepted. Only the reasons are missing: "
    "say why the relations and numbers you used apply."
)
# The stage "I need more help" moves to.
_LOWER_STAGE = {GUIDED: "Walkthrough", COACHED: "Guided"}
_PLAN_LINES = {
    "reaches": "That plan can reach the answer. Start working.",
    "fails": "That plan won't reach the answer as stated.",
    "unclear": "Tell me a little more about how you will get to the answer.",
}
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
    "reason": "Say why that relation and those numbers apply.",
    "which_step": "Say which step your value is for.",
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
    attempt_text: str = ""  # every student message of the attempt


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
            _JUDGE_SYSTEMS[stage],
            _JUDGE_PAYLOADS[stage](turn, state, stage, readings),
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
    if fixed := _fixed_reply(transition):
        return TutorReply(fixed, [], usage_totals(spent), False)
    payload = build_writer_payload(transition, turn)
    offered = tuple(turn.sources.by_id())
    schema = _writer_schema(offered, stage=transition.stage)
    leaks = _leak_context(
        turn,
        transition.state,
        transition.stage,
        writer_text=_writer_text(payload),
        hinted_step=transition.hint_step,
        shown_steps=transition.closed_steps,
    )
    violations: list[str] = []
    for draft in (1, 2):
        if draft == 2:
            if deadline - time.monotonic() < REGENERATE_NEEDS_S:
                break
            payload = {**payload, "violation": violations}
        try:
            result = await _call(
                "tutor_writer", _WRITER_SYSTEMS[transition.stage], payload, schema, deadline
            )
        except (StructuredLLMError, TimeoutError) as exc:
            if draft == 1:
                raise TutorUnavailableError(student_message=student_row) from exc
            if isinstance(exc, StructuredLLMError) and exc.usage:
                spent.append(exc.usage)
            break
        spent.append(result.usage)
        on_draft()
        text = storable_text(result.data["reply"])
        content, chips = render_sources(text, result.data.get("cited", []), turn.sources)
        violations = check_draft(text, chips, leaks, transition.stage, offered)
        if not violations and transition.stage != WALKTHROUGH:
            violations, billed = await check_withheld(
                text, leaks, ask=functools.partial(_call, deadline=deadline)
            )
            spent += billed
        if not violations:
            return TutorReply(content, chips, usage_totals(spent), False)
    step = _logged_step(transition)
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
    transition = _as_rendered(transition)
    return _PAYLOADS[transition.stage](transition, turn)


def _as_rendered(transition: Transition) -> Transition:
    """A drop into Walkthrough in the turns that stage's pinned prompt describes."""
    if transition.kind != "drop_down" or transition.stage != WALKTHROUGH:
        return transition
    return replace(transition, kind="feedback" if transition.closed_steps else "open")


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
            "sources": _source_lines(turn),
            "student_message": turn.student_message,
        }
    )


def _guided_step(
    turn: TurnContext,
    state: PracticeState,
    position: int,
    say_mistake: int | None,
    clean: Callable[[str], str | None],
) -> dict[str, Any]:
    """An open step at Guided: no instruction, input or display, and the formula's
    name only once revealed. The why of a step to be explained can state the
    explanation, so it waits for a hint or for the step to close."""
    step, own = turn.script.steps[position], state.steps[position]
    leaks = _leak_context(turn, state, GUIDED)

    def unplaced(text: str) -> str | None:
        kept = clean(text)
        return None if kept is None or places_a_given(kept, leaks) else kept

    asks_why = any(isinstance(check, StoredIdeaCheck) for check in step.checks)
    held = asks_why and not own.hints and position not in state.done_steps
    return _present(
        {
            "number": position + 1,
            "name": clean(state.step_names[position]),
            "why": None if held else unplaced(step.why),
            "nudge": clean(step.hints.nudge) if own.nudged else None,
            "formula_name": clean(step.formula.name) if own.formula_revealed else None,
            "usual_mistake": unplaced(step.usual_mistake) if say_mistake == position else None,
            "owes_reason": own.needs_reason or None,
            "may_place_values": bool(own.hints) or None,
        }
    )


def _guided_payload(transition: Transition, turn: TurnContext) -> dict[str, Any]:
    state, script = transition.state, turn.script
    leaks = _leak_context(turn, state, transition.stage)

    def clean(text: str) -> str | None:
        return scrub_for_student(text, leaks)

    position = _step_in_play(transition)
    closed = transition.kind != "open" and bool(transition.closed_steps)
    step = _guided_step(turn, state, position, transition.say_mistake, clean)
    if closed:
        step |= _revealed(state, script, position, clean)
    just_closed = transition.closed_steps[:1] if closed else ()
    return _present(
        {
            "stage": "guided",
            "turn": transition.kind,
            "miss": transition.miss,
            "problem": turn.problem.problem_text,
            "closed_steps": [
                _closed_line(state, done, clean)
                for done in state.done_steps
                if done not in just_closed
            ],
            "step": step,
            "verdicts": [_verdict(script.steps[position], v, clean) for v in transition.verdicts],
            "asks": [_ask(script.steps[position], ask) for ask in transition.asks],
            "chose_formula": transition.chose_formula or None,
            "offer": transition.offer,
            "hint_given": transition.hint_given,
            "next_step": _guided_step(
                turn, state, transition.entered_step, transition.say_mistake, clean
            )
            if closed and transition.entered_step is not None
            else None,
            "problem_finished": transition.completes,
            "history": [dict(line) for line in turn.history],
            "sources": _source_lines(turn),
            "student_message": turn.student_message,
        }
    )


def _coached_hint(
    transition: Transition, turn: TurnContext, clean: Callable[[str], str | None]
) -> dict[str, Any] | None:
    position = transition.hint_step
    if position is None:
        return None
    step = turn.script.steps[position]
    named = transition.hint_given == "formula"
    return _present(
        {
            "name": clean(transition.state.step_names[position]),
            "nudge": None if named else clean(step.hints.nudge),
            "formula_name": clean(step.formula.name) if named else None,
        }
    )


def _shown_value(check: StoredNumericCheck) -> str:
    """The stored value carries far more figures than the writer should copy."""
    return format_value(Decimal(check.expected_value))


def _closed_now(
    state: PracticeState,
    script: StoredScript,
    position: int,
    clean: Callable[[str], str | None],
) -> dict[str, Any]:
    """A step Coached has just closed: its values, to explain rounding, and no more."""
    return _present(
        {
            "name": clean(state.step_names[position]),
            "results": [
                {"symbol": c.symbol, "expected_value": _shown_value(c), "unit": c.unit}
                for c in script.steps[position].checks
                if isinstance(c, StoredNumericCheck)
            ],
        }
    )


def _coached_payload(transition: Transition, turn: TurnContext) -> dict[str, Any]:
    """Nothing about a step still to do, but what a hint of this turn gives."""
    state, script = transition.state, turn.script
    leaks = _leak_context(turn, state, transition.stage, hinted_step=transition.hint_step)

    def clean(text: str) -> str | None:
        return scrub_for_student(text, leaks)

    position, mistaken = transition.step, transition.say_mistake
    return _present(
        {
            "stage": "coached",
            "turn": transition.kind,
            "miss": transition.miss,
            "problem": turn.problem.problem_text,
            "plan": transition.plan,
            "plan_failing_quote": transition.plan_failing_quote,
            "wrong_value": transition.wrong_value or None,
            "done_steps": [
                name for done in state.done_steps if (name := clean(state.step_names[done]))
            ],
            "closed_now": [
                _closed_now(state, script, done, clean) for done in transition.closed_steps
            ],
            "hint": _coached_hint(transition, turn, clean),
            # A missing part is script text about work still open, so it is withheld.
            "verdicts": []
            if position is None
            else [_verdict(script.steps[position], v, lambda _: None) for v in transition.verdicts],
            "asks": [_ask(_asked_step(script, position), ask) for ask in transition.asks],
            "offer": transition.offer,
            "usual_mistake": None
            if mistaken is None
            else clean(script.steps[mistaken].usual_mistake),
            "problem_finished": transition.completes,
            "history": [dict(line) for line in turn.history[-COACHED_HISTORY:]],
            "sources": _source_lines(turn),
            "student_message": turn.student_message,
        }
    )


_PAYLOADS: Mapping[int, Callable[[Transition, TurnContext], dict[str, Any]]] = {
    WALKTHROUGH: _walkthrough_payload,
    GUIDED: _guided_payload,
    COACHED: _coached_payload,
}


def _present(fields: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in fields.items() if value is not None}


def _source_lines(turn: TurnContext) -> list[dict[str, str]]:
    return [
        {"id": source_id, "text": snippet.text}
        for source_id, snippet in turn.sources.by_id().items()
    ]


def _logged_step(transition: Transition) -> int | None:
    if transition.stage != COACHED:
        return _step_in_play(_as_rendered(transition))
    closed = transition.closed_steps
    return transition.hint_step if transition.hint_step is not None else next(iter(closed), None)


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
                        "expected_value": _shown_value(check),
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


def _asked_step(script: StoredScript, position: int | None) -> StoredStep | None:
    return None if position is None else script.steps[position]


def _ask(step: StoredStep | None, ask: Ask) -> dict[str, Any]:
    if ask.check is None or ask.what == "which_step":  # which_step: about no step yet
        return {"ask_for": ask.what}
    assert step is not None
    return _present(
        {
            "ask_for": ask.what,
            "about": _about(step, ask.check),
            "unit": _asked_unit(step, ask),
        }
    )


def _asked_unit(step: StoredStep, ask: Ask) -> str | None:
    """A reason is not a value, so asking for one names no unit."""
    if ask.what == "reason" or ask.check is None:
        return None
    return _unit_wanted(step, ask.check)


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


def _writer_schema(offered: Sequence[str], *, stage: int = WALKTHROUGH) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    if offered:  # an empty enum is likely to be refused by the API
        fields["cited"] = _array({"type": "string", "enum": list(offered)})
    if stage == WALKTHROUGH:  # the one stage whose pinned prompt asks for it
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
    turn: TurnContext,
    state: PracticeState,
    stage: int,
    *,
    writer_text: str = "",
    hinted_step: int | None = None,
    shown_steps: Sequence[int] = (),
) -> LeakContext:
    if stage == COACHED:  # what was typed stays usable for the whole attempt
        said = [turn.attempt_text]
    else:
        said = [line["text"] for line in turn.history if line["role"] == "student"]
    return leak_context(
        turn.script,
        state,
        stage=stage,
        problem=turn.problem,
        student_text="\n".join([*said, turn.student_message]),
        writer_text=writer_text,
        hinted_step=hinted_step,
        shown_steps=shown_steps,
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

    typed = ("student_message", "plan_failing_quote")
    own = {key: value for key, value in payload.items() if key not in typed}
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


def _check_fields(
    checks: Sequence[StoredCheck], numeric: list[int], idea: list[int], symbolic: list[int]
) -> dict[str, Any]:
    """``kind``, and one array for each sort of check there is to answer.

    The lists hold positions in ``checks``, which are the numbers the judge uses.
    """
    fields: dict[str, Any] = {"kind": {"type": "string", "enum": list(get_args(JudgeKind))}}
    if idea or symbolic:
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


def _walkthrough_judge_fields(
    script: StoredScript, state: PracticeState, readings: Readings
) -> dict[str, Any]:
    numeric, idea, symbolic = _open_checks(script, state, readings)
    assert state.current is not None
    return _check_fields(script.steps[state.current].checks, numeric, idea, symbolic)


def _guided_judge_fields(
    script: StoredScript, state: PracticeState, readings: Readings
) -> dict[str, Any]:
    return _walkthrough_judge_fields(script, state, readings) | {
        "gave_reason": {"type": "boolean"},
        "reason_quote": {"type": "string"},
        "named_formula": {"type": "boolean"},
    }


def _coached_checks(
    script: StoredScript, state: PracticeState, readings: Readings
) -> tuple[list[StoredCheck], list[int], list[int], list[int]]:
    """Every undone step's open checks in ``coached``'s flat numbering, and which of
    them are numeric, idea and unreadable symbolic."""
    items = open_checks(state, script)
    checks = [item.check for item in items]
    return (
        checks,
        [n for n, check in enumerate(checks) if isinstance(check, StoredNumericCheck)],
        [n for n, check in enumerate(checks) if isinstance(check, StoredIdeaCheck)],
        [
            n
            for n, item in enumerate(items)
            if isinstance(item.check, StoredSymbolicCheck)
            and readings.by_step[item.step].symbolic.get(item.check_index) == "unreadable"
        ],
    )


def _coached_judge_fields(
    script: StoredScript, state: PracticeState, readings: Readings
) -> dict[str, Any]:
    fields = _check_fields(*_coached_checks(script, state, readings))
    undone = [n for n in range(len(script.steps)) if n not in state.done_steps]
    step = {"type": "integer", "enum": undone}
    # A done step too: working it again is not "a route that cannot be checked".
    any_step = {"type": "integer", "enum": list(range(len(script.steps)))}
    fields["matched_step"] = {"anyOf": [any_step, {"type": "null"}]}
    fields["verifiable"] = {"type": "boolean"}
    fields["reasons"] = _array(_object({"step": step, "quote": {"type": "string"}}))
    if not (state.plan.accepted or state.done_steps):
        fields["plan_verdict"] = {"type": "string", "enum": list(get_args(PlanVerdict))}
        fields["plan_quote"] = {"type": "string"}
        fields["plan_failing_quote"] = {"type": "string"}
    return fields


_JUDGE_FIELDS: Mapping[int, Callable[[StoredScript, PracticeState, Readings], dict[str, Any]]] = {
    WALKTHROUGH: _walkthrough_judge_fields,
    GUIDED: _guided_judge_fields,
    COACHED: _coached_judge_fields,
}


def _saved(number: int, check: StoredCheck) -> dict[str, Any]:
    assert isinstance(check, StoredNumericCheck)
    return _present(
        {
            "check": number,
            "symbol": check.symbol,
            "saved_value": check.expected_value,
            "unit": check.unit,
        }
    )


def _idea_criteria(
    number: int, check: StoredCheck, clean: Callable[[str], str | None]
) -> dict[str, Any]:
    assert isinstance(check, StoredIdeaCheck)
    return _present(
        {
            "check": number,
            "expected_text": clean(check.expected_text),
            "accept": [
                {"id": part.id, "text": text} for part in check.accept if (text := clean(part.text))
            ],
        }
    )


def _symbolic_criteria(number: int, check: StoredCheck) -> dict[str, Any]:
    assert isinstance(check, StoredSymbolicCheck)
    return {
        "check": number,
        "symbol": check.symbol,
        "relation": check.verify.kind,
        "of": check.verify.of,
        "variable": check.variable,
        "up_to_constant": check.up_to_constant,
    }


def _criteria_cleaner(
    turn: TurnContext, state: PracticeState, stage: int
) -> Callable[[str], str | None]:
    """Numbers only: the judge needs the formula's name and the idea's text."""
    leaks = _leak_context(turn, state, stage)
    return lambda text: scrub_script_text(text, leaks)


def _judge_payload(
    turn: TurnContext, state: PracticeState, stage: int, readings: Readings
) -> dict[str, Any]:
    """The criteria, with the saved value and unit of each open numeric check."""
    assert state.current is not None
    step = turn.script.steps[state.current]
    numeric, idea, symbolic = _open_checks(turn.script, state, readings)
    clean = _criteria_cleaner(turn, state, stage)
    return {
        "problem": turn.problem.problem_text,
        "step": _present({"name": clean(step.name), "instruction": clean(step.instruction)}),
        "numeric_checks": [_saved(index, step.checks[index]) for index in numeric],
        "idea_checks": [_idea_criteria(index, step.checks[index], clean) for index in idea],
        "symbolic_checks": [_symbolic_criteria(index, step.checks[index]) for index in symbolic],
        "history": [dict(line) for line in turn.history],
        "student_message": turn.student_message,
    }


def _guided_judge_payload(
    turn: TurnContext, state: PracticeState, stage: int, readings: Readings
) -> dict[str, Any]:
    """Stage 1's, and what a reason and a chosen relation are judged against."""
    payload = _judge_payload(turn, state, stage, readings)
    assert state.current is not None
    step = turn.script.steps[state.current]
    clean = _criteria_cleaner(turn, state, stage)
    payload["step"] |= _present(
        {
            "why": clean(step.why),
            "formula": _present(
                {
                    "name": clean(step.formula.name),
                    "aliases": [a for alias in step.formula.aliases if (a := clean(alias))],
                    "display": clean(step.formula.display) if step.formula.display else None,
                }
            ),
        }
    )
    return payload


def _coached_judge_payload(
    turn: TurnContext, state: PracticeState, stage: int, readings: Readings
) -> dict[str, Any]:
    script = turn.script
    checks, numeric, idea, symbolic = _coached_checks(script, state, readings)
    at = [item.step for item in open_checks(state, script)]
    clean = _criteria_cleaner(turn, state, stage)
    return {
        "problem": turn.problem.problem_text,
        "steps": [
            _present(
                {
                    "step": position,
                    "name": clean(step.name),
                    "instruction": clean(step.instruction),
                    "formula": clean(step.formula.name),
                    "quantities": [
                        _present({"symbol": check.symbol, "unit": getattr(check, "unit", None)})
                        for check in step.checks
                        if not isinstance(check, StoredIdeaCheck)
                    ],
                }
            )
            for position, step in enumerate(script.steps)
            if position not in state.done_steps
        ],
        "done_steps": [
            _present(
                {
                    "step": position,
                    "name": clean(script.steps[position].name),
                    "instruction": clean(script.steps[position].instruction),
                }
            )
            for position in state.done_steps
        ],
        "numeric_checks": [_saved(n, checks[n]) | {"step": at[n]} for n in numeric],
        "idea_checks": [_idea_criteria(n, checks[n], clean) | {"step": at[n]} for n in idea],
        "symbolic_checks": [_symbolic_criteria(n, checks[n]) | {"step": at[n]} for n in symbolic],
        "history": [dict(line) for line in turn.history[-COACHED_HISTORY:]],
        "student_message": turn.student_message,
    }


_JUDGE_PAYLOADS: Mapping[
    int, Callable[[TurnContext, PracticeState, int, Readings], dict[str, Any]]
] = {
    WALKTHROUGH: _judge_payload,
    GUIDED: _guided_judge_payload,
    COACHED: _coached_judge_payload,
}


# --- replies written by code -----------------------------------------------------------


def decline_reply() -> str:
    return _DECLINE


def _offer_line(transition: Transition) -> str | None:
    if transition.offer == "hint":
        return _HINT_OFFER
    if transition.offer == "more_help":
        lower = _LOWER_STAGE[transition.stage]
        return f'I have no further hint to give here. "I need more help" moves you down to {lower}.'
    return None


def _fixed_reply(transition: Transition) -> str | None:
    """The turns code words by itself; no writer is called."""
    if transition.kind == "decline":
        return decline_reply()
    if transition.kind == "unverifiable":
        return _UNVERIFIABLE
    if transition.kind == "hint_offer":
        line = _hint_offer_reply(transition)
        if transition.wrong_value:
            return f"{_WRONG_VALUE} {_PLAN_ASK}\n\n{line}"
        return line
    if transition.kind == "open" and transition.stage == COACHED:
        return _COACHED_OPENING
    return None


def _hint_offer_reply(transition: Transition) -> str | None:
    state = transition.state
    # No hint is left because nothing but the why is missing. Coached has no
    # step in play, so every undone step must owe only that.
    if state.current is None:
        undone = (s for n, s in enumerate(state.steps) if n not in state.done_steps)
        if all(step.needs_reason for step in undone):
            return _REASONS_OWED
    elif state.steps[state.current].needs_reason:
        return _REASON_OWED
    return _offer_line(transition)


def fallback_reply(transition: Transition, turn: TurnContext) -> str:
    """The reply when no draft may be sent, from stored text the stage allows."""
    if fixed := _fixed_reply(transition):
        return fixed
    transition = _as_rendered(transition)
    if transition.stage == WALKTHROUGH:
        return _walkthrough_fallback(transition, turn)
    return _earned_fallback(transition, turn)


def _walkthrough_fallback(transition: Transition, turn: TurnContext) -> str:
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
                clean(check.expected_text)
                if isinstance(check, StoredIdeaCheck)
                else _as_maths(clean(check.worked_line))
                for check in script.steps[position].checks
            ]
    elif transition.kind == "question":
        lines.append("I can't answer that just now.")
    elif transition.miss:
        lines += _miss_lines(transition)
    lines += _ask_lines(transition, script.steps[position])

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


def _as_maths(line: str | None) -> str | None:
    """A stored worked line is bare LaTeX, which the UI shows as code. An escaped
    dollar sign in it is an amount, not a delimiter."""
    if line is None or re.search(r"(?<!\\)\$", line):
        return line
    return f"${line}$"


def _miss_lines(transition: Transition) -> list[str]:
    causes = {_CAUSE_LINES[v.cause] for v in transition.verdicts if v.cause in _CAUSE_LINES}
    return ["Not quite yet.", *sorted(causes)]


def _ask_lines(transition: Transition, step: StoredStep | None) -> list[str]:
    lines = []
    for ask in transition.asks:
        unit = None if step is None or ask.what == "which_step" else _asked_unit(step, ask)
        lines.append(_ASK_LINES[ask.what] + (f" Give it in {unit}." if unit else ""))
    return lines


def _earned_fallback(transition: Transition, turn: TurnContext) -> str:
    """Guided and Coached: no instruction or input, and a formula only once earned."""
    state, script = transition.state, turn.script
    leaks = _leak_context(turn, state, transition.stage, hinted_step=transition.hint_step)

    def clean(text: str) -> str | None:
        held = states_open_value(text, leaks) or names_withheld(text, leaks)
        return None if held else text

    coached = transition.stage == COACHED
    closed = transition.kind != "open" and bool(transition.closed_steps)
    lines: list[str | None] = []
    if transition.wrong_value:
        lines.append(_WRONG_VALUE)
    if transition.plan:
        quote = transition.plan_failing_quote
        lines.append(_PLAN_LINES[transition.plan])
        lines.append(f'The part to look at: "{quote}"' if quote else None)
    if closed:
        position = transition.closed_steps[0]
        outcome = state.steps[position].outcome or "own"
        lines.append(_OUTCOME_LINES[outcome])
        if outcome == "shown":
            shown = _revealed(state, script, position, clean)
            lines += [_as_maths(result.get("worked_line")) for result in shown.get("results", [])]
            lines += shown.get("expected_text", [])
    elif transition.kind == "question":
        lines.append("I can't answer that just now.")
    elif transition.miss:
        lines += _miss_lines(transition)
    if coached and not closed and any(ask.what == "reason" for ask in transition.asks):
        lines.append(_REASON_OWED)  # no step is named at Coached, so say what was accepted
    else:
        lines += _ask_lines(
            transition, _asked_step(script, transition.step if coached else state.current)
        )

    say_mistake = transition.say_mistake
    if coached:
        if hint := _coached_hint(transition, turn, clean):
            lines += _step_lines(hint)
    else:
        opening = transition.kind == "open" or closed
        current = transition.entered_step if opening else state.current
        if current is not None and (transition.hint_given or not transition.asks):
            lines += _step_lines(_guided_step(turn, state, current, None, clean))
            checks = script.steps[current].checks
            ideas_only = all(isinstance(check, StoredIdeaCheck) for check in checks)
            asked = _EXPLAIN if ideas_only else _CHOOSE
            lines.append(_REASON_OWED if state.steps[current].needs_reason else asked)
    if say_mistake is not None and (mistake := clean(script.steps[say_mistake].usual_mistake)):
        if not places_a_given(mistake, leaks):
            lines.append(f"A common mistake: {mistake}")
    lines.append(_offer_line(transition))
    if transition.completes:
        lines.append("That was the last step. Your recap is ready.")
    return "\n\n".join(line for line in lines if line) or "Keep going."


def _step_lines(step: Mapping[str, Any]) -> list[str | None]:
    """A Guided step or a Coached hint, as the writer would have been sent it."""
    name, formula = step.get("name"), step.get("formula_name")
    return [
        f"**{name}**" if name else None,
        step.get("why"),
        step.get("nudge"),
        f"Use: {formula}" if formula else None,
    ]
