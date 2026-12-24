"""What one practice turn does, decided by code (contracts 6.5).

Pure: no database, no model call, no SymPy. The judge only reports what the
student said; every number is judged by ``numeric_verdict`` and every
transition is made here. Stage 1 only; stages 2 and 3 are the plug points
``_needs_judge_*`` and ``_decide_*``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.numeric_verdict import (
    NumericVerdict,
    SymbolicVerdict,
    judge_numeric,
    judge_symbolic,
)
from apollo.stages.numparse import find_numbers, prepare
from apollo.stages.practice.state import (
    MISS_LIMIT,
    TURN_LIMIT,
    EarlyValue,
    PracticeState,
    ReportedValue,
    StepState,
    build_summary,
)
from apollo.stages.script_schema import (
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    StoredSymbolicCheck,
    evaluation_inputs,
)

_LOG = logging.getLogger(__name__)

Action = Literal["open", "answer", "hint", "more_help", "retry"]
RefusalCode = Literal["action_not_allowed", "practice_turn_conflict", "turn_limit_reached"]
JudgeKind = Literal["answer", "question", "give_up", "off_topic", "hint_request"]
TransitionKind = Literal["open", "feedback", "question", "ask", "decline"]
AskWhat = Literal["digits", "unit", "which_number", "value", "plain_form"]

# A number code could not read in full. It is asked again and never a miss.
_HALF_READ: Mapping[str, AskWhat] = {
    "too_coarse": "digits",
    "unit_unknown": "unit",
    "ambiguous": "which_number",
}
# Readings the judge's transcription may replace; no number at all is one too.
_REREADABLE = frozenset({"no_number", "unit_unknown", "ambiguous"})
_PLAIN_NUMBER = re.compile(r"[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?")
# "P2 =": a name, not the writing of a unit.
_NAMED = re.compile(r"[a-z]+_?\d*\s*[=≈]")
_UNIT_TEXT = re.compile(r"[a-z%$€£°µμω]")


class _JudgeModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class IdeaJudgement(_JudgeModel):
    check: int  # index among the current step's checks
    met: bool
    missing_part: str | None = None
    evidence_quote: str = ""


class StatedValue(_JudgeModel):
    """What the student wrote for a numeric check, as the judge transcribed it."""

    check: int
    number: str
    unit: str = ""
    quote: str


class JudgeResult(_JudgeModel):
    """The judge's answer. It has no field that says a number is right or wrong."""

    kind: JudgeKind
    idea: list[IdeaJudgement] = Field(default_factory=list)
    stated: list[StatedValue] = Field(default_factory=list)
    # Stages 2 and 3; stage 1 does not ask for these.
    gave_reason: bool = False
    reason_quote: str | None = None
    named_formula: bool = False
    matched_step: int | None = None
    verifiable: bool = True
    plan_verdict: Literal["reaches", "fails", "unclear"] | None = None
    plan_failing_quote: str | None = None


@dataclass(frozen=True)
class Readings:
    """What code read in one message."""

    # Unmet numeric checks of the current step; None: no number here answers it.
    numeric: Mapping[int, NumericVerdict | None]
    symbolic: Mapping[int, SymbolicVerdict]  # unmet symbolic checks of the current step
    early: Mapping[str, NumericVerdict]  # results of later steps, by symbol


class _Open(NamedTuple):
    """A numeric check still to be satisfied, and where it is."""

    position: int
    check_index: int
    check: StoredNumericCheck


@dataclass(frozen=True)
class CheckVerdict:
    """Never a value: this is passed on to the reply writer."""

    check: int
    outcome: str
    cause: str | None = None
    part: str | None = None
    carried: tuple[str, ...] = ()


@dataclass(frozen=True)
class Ask:
    what: AskWhat
    check: int


@dataclass(frozen=True)
class Transition:
    state: PracticeState
    stage: int
    kind: TransitionKind
    miss: bool = False
    verdicts: tuple[CheckVerdict, ...] = ()  # for the step that was current
    asks: tuple[Ask, ...] = ()
    closed_steps: tuple[int, ...] = ()
    entered_step: int | None = None
    say_mistake: int | None = None
    completes: bool = False


def refuse(
    action: Action, *, stage: int, opened: bool, turns: int, pending: bool
) -> RefusalCode | None:
    """The action rules of contracts 6.4, or ``None`` when the turn may run."""
    if opened == (action == "open"):  # open runs once, everything else only after it
        return "action_not_allowed"
    if stage == WALKTHROUGH and action in ("hint", "more_help"):
        return "action_not_allowed"
    if turns >= TURN_LIMIT and action != "more_help":
        return "turn_limit_reached"
    if action == "retry" and not pending:
        return "practice_turn_conflict"
    return None


def read_message(state: PracticeState, script: StoredScript, message: str) -> Readings:
    """Read ``message`` against every open check of the current step.

    A number that answers another check is credited to that check, and is then
    neither a miss nor a question for the check that was being read.
    """
    current = state.current
    assert current is not None  # a finished attempt takes no turns
    step = script.steps[current]
    met = set(state.steps[current].met)
    values = _student_values(state)
    unmet = _unmet_numeric(state, script)
    numeric: dict[int, NumericVerdict | None] = {}
    early: dict[str, NumericVerdict] = {}
    claimed: set[str] = set()  # symbols this message has answered
    used = _used_numbers(state, script)

    def judge(target: _Open, text: str) -> NumericVerdict:
        taken = claimed | {target.check.symbol}
        return judge_numeric(
            text,
            target.check,
            inputs=evaluation_inputs(script.steps[target.position], target.check_index),
            reported=values,
            later=[other.check for other in unmet if other.check.symbol not in taken],
        )

    def credit(target: _Open, verdict: NumericVerdict) -> None:
        claimed.add(target.check.symbol)
        used.add(_written(verdict))
        if verdict.value is not None:
            values[target.check.symbol] = verdict.value
        if target.position == current:
            numeric[target.check_index] = verdict
        else:
            early[target.check.symbol] = verdict

    for target in unmet:
        if target.position != current or target.check_index in numeric:
            continue
        verdict = judge(target, message)
        if verdict.outcome == "early":
            other = next(o for o in unmet if o.check.symbol == verdict.matched_symbol)
            if _written(verdict) not in used:
                # The same number again, now in the unit of the check it answers.
                restated = judge(other, _written(verdict))
                if restated.is_accepted:
                    credit(other, restated)
            numeric[target.check_index] = None if other.position == current else verdict
            # "4 m/s and 194000 Pa": the pick answered another check, so one of
            # the other numbers may answer this one. Only acceptance counts here.
            for number in find_numbers(message):
                alone = judge(target, f"{number.raw} {number.unit_text}".strip())
                if alone.is_accepted and _written(alone) not in used:
                    credit(target, alone)
                    break
        elif verdict.is_accepted:
            credit(target, verdict)
        elif verdict.written and _written(verdict) in used:
            numeric[target.check_index] = None
        else:
            used.add(_written(verdict))
            numeric[target.check_index] = verdict
            if verdict.is_miss and verdict.value is not None:
                values[target.check.symbol] = verdict.value

    # "v2 = 4 m/s, P2 = 194000 Pa": a later result the message names outright.
    prepared = prepare(message)
    for target in unmet:
        symbol = target.check.symbol
        if target.position == current or symbol in claimed or not _names(prepared, symbol):
            continue
        verdict = judge(target, message)
        if verdict.is_accepted and _written(verdict) not in used:
            credit(target, verdict)

    symbolic = {
        index: judge_symbolic(message, check)
        for index, check in enumerate(step.checks)
        if isinstance(check, StoredSymbolicCheck) and index not in met
    }
    return Readings(numeric=numeric, symbolic=symbolic, early=early)


def _unmet_numeric(state: PracticeState, script: StoredScript) -> list[_Open]:
    """Numeric checks not yet satisfied, this step's first."""
    current = state.current
    assert current is not None
    met = state.steps[current].met
    return [
        _Open(position, index, check)
        for position, step in enumerate(script.steps)
        if position >= current and position not in state.done_steps
        for index, check in enumerate(step.checks)
        if isinstance(check, StoredNumericCheck) and not (position == current and index in met)
    ]


def _used_numbers(state: PracticeState, script: StoredScript) -> set[str]:
    """The numbers that already satisfied a check of the current step, as written."""
    assert state.current is not None
    own = state.steps[state.current]
    return {
        own.reported[check.symbol].text
        for index, check in enumerate(script.steps[state.current].checks)
        if index in own.met and isinstance(check, StoredNumericCheck)
    }


def _with_stated(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult
) -> Readings:
    """``readings`` with the judge's transcription where the raw message was not accepted.

    Code still decides: the transcription goes through ``judge_numeric`` like any
    other text.
    """
    current = state.current
    assert current is not None
    step = script.steps[current]
    unmet = _unmet_numeric(state, script)
    numeric = dict(readings.numeric)
    values = _student_values(state)
    used = _used_numbers(state, script)
    answered = set(readings.early)
    for index, raw in readings.numeric.items():
        check = step.checks[index]
        assert isinstance(check, StoredNumericCheck)
        if raw is not None and raw.is_accepted:
            answered.add(check.symbol)
            used.add(_written(raw))
            if raw.value is not None:
                values[check.symbol] = raw.value
    for item in judge.stated:
        if item.check not in numeric:
            continue
        raw = numeric[item.check]
        if raw is not None and not (raw.is_miss or raw.outcome in _REREADABLE):
            continue
        check = step.checks[item.check]
        assert isinstance(check, StoredNumericCheck)
        verdict = judge_numeric(
            f"{item.number} {item.unit}".strip(),
            check,
            inputs=evaluation_inputs(step, item.check),
            reported=values,
            later=[o.check for o in unmet if o.check.symbol not in answered | {check.symbol}],
        )
        if _written(verdict) in used:
            continue
        numeric[item.check] = verdict
        if verdict.is_accepted:
            answered.add(check.symbol)
            used.add(_written(verdict))
    return Readings(numeric=numeric, symbolic=readings.symbolic, early=readings.early)


def _student_values(state: PracticeState) -> dict[str, Decimal]:
    values = {
        symbol: Decimal(item.value)
        for step in state.steps
        for symbol, item in step.reported.items()
    }
    values.update({symbol: Decimal(item.value) for symbol, item in state.early.items()})
    return values


def _written(verdict: NumericVerdict) -> str:
    return f"{verdict.written} {verdict.unit or ''}".strip()


def _names(prepared: str, symbol: str) -> bool:
    """Whether the message writes ``<symbol> =``, spelled as ``numparse`` reads it."""
    spelled = "_?".join(re.findall(r"[A-Za-z]+|\d+", symbol))
    pattern = rf"(?<![A-Za-z0-9_]){spelled}\s*[=≈]"
    return bool(spelled) and re.search(pattern, prepared, flags=re.IGNORECASE) is not None


def _plain(text: str) -> str:
    """Case, spacing and thousands separators levelled, for comparing a quote."""
    words = " ".join(text.casefold().replace("−", "-").split())
    return re.sub(r"(?<=\d)[, ](?=\d{3}(?!\d))", "", words)


def _whole(part: str) -> str:
    """A pattern for ``part`` that does not start or end inside a number."""
    before = r"(?<![\d.,/\-])" if part[0] in "0123456789." else ""
    after = r"(?![.,]?\d|e[-+]?\d|\s?/\s?\d|\s?[x*×]\s?10)" if part[-1].isdigit() else ""
    return before + re.escape(part) + after


def _is_transcribed(item: StatedValue, message: str) -> bool:
    """Whether the message holds the quote, the quote the number, and the unit is backed."""
    said, quote, number = _plain(message), _plain(item.quote), _plain(item.number)
    if not quote or not _PLAIN_NUMBER.fullmatch(number):
        return False
    if not (re.search(_whole(quote), said) and re.search(_whole(number), quote)):
        return False
    rest = _NAMED.sub("", quote).replace(number, "", 1)
    return not item.unit.strip() or _UNIT_TEXT.search(rest) is not None


def verify_quotes(judge: JudgeResult, message: str) -> JudgeResult:
    """An accepting verdict, or a transcribed value, stands only on what the student wrote."""
    said = " ".join(message.split())

    def quoted(quote: str | None) -> bool:
        words = " ".join((quote or "").split())
        return bool(words) and words in said

    return judge.model_copy(
        update={
            "idea": [
                item.model_copy(update={"met": item.met and quoted(item.evidence_quote)})
                for item in judge.idea
            ],
            "stated": [item for item in judge.stated if _is_transcribed(item, message)],
            "gave_reason": judge.gave_reason and quoted(judge.reason_quote),
        }
    )


def needs_judge(state: PracticeState, script: StoredScript, stage: int, readings: Readings) -> bool:
    """Whether code cannot decide this answer alone."""
    if stage == GUIDED:
        return _needs_judge_guided(state, script, readings)
    if stage == COACHED:
        return _needs_judge_coached(state, script, readings)
    assert state.current is not None
    met = state.steps[state.current].met
    open_idea = any(
        isinstance(check, StoredIdeaCheck) and index not in met
        for index, check in enumerate(script.steps[state.current].checks)
    )
    # A miss is never charged before the judge has had the chance to remove it, and
    # the judge reads what code could not before the student is asked again.
    return (
        open_idea
        or any(
            v is None or v.is_miss or v.outcome in _REREADABLE for v in readings.numeric.values()
        )
        or any(v != "correct" for v in readings.symbolic.values())
    )


def _needs_judge_guided(state: PracticeState, script: StoredScript, readings: Readings) -> bool:
    raise NotImplementedError("Guided turns are not built yet")


def _needs_judge_coached(state: PracticeState, script: StoredScript, readings: Readings) -> bool:
    raise NotImplementedError("Coached turns are not built yet")


def decide(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    """The transition for an ``open`` or ``answer`` turn that ``refuse`` allowed.

    ``retry`` is decided as the action of the turn it re-runs. ``judge`` has
    been through ``verify_quotes``.
    """
    if stage == GUIDED:
        result = _decide_guided(state, script, action, readings, judge)
    elif stage == COACHED:
        result = _decide_coached(state, script, action, readings, judge)
    elif action == "open":
        result = _open_walkthrough(state, script)
    elif action == "answer" and readings is not None:
        result = _answer_walkthrough(state, script, readings, judge)
    else:
        raise ValueError(f"Walkthrough has no transition for {action!r}")
    _LOG.info(
        "apollo_practice_decision stage=%s step=%s kind=%s miss=%s closed=%s",
        stage,
        state.current,
        result.kind,
        result.miss,
        list(result.closed_steps),
    )
    return result


def _decide_guided(
    state: PracticeState,
    script: StoredScript,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    raise NotImplementedError("Guided turns are not built yet")


def _decide_coached(
    state: PracticeState,
    script: StoredScript,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    raise NotImplementedError("Coached turns are not built yet")


def _open_walkthrough(state: PracticeState, script: StoredScript) -> Transition:
    steps = list(state.steps)
    entered, say_mistake, closed = _enter_next(script, steps, {}, list(state.done_steps))
    return Transition(
        state=state.model_copy(update={"current": entered, "steps": steps}),
        stage=WALKTHROUGH,
        kind="open",
        closed_steps=closed,
        entered_step=entered,
        say_mistake=say_mistake,
    )


@dataclass
class _Marks:
    """What this message did to the checks of the current step."""

    met: set[int]
    reported: dict[str, ReportedValue]
    verdicts: list[CheckVerdict]
    asks: list[Ask]
    wrong_numbers: dict[str, NumericVerdict]  # by symbol
    wrong_symbolic: bool = False
    unmet_idea: bool = False


def _mark_step(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult | None
) -> _Marks:
    assert state.current is not None
    own = state.steps[state.current]
    ideas = {item.check: item for item in judge.idea} if judge else {}
    marks = _Marks(set(), dict(own.reported), [], [], {})
    for index, check in enumerate(script.steps[state.current].checks):
        if index in own.met:
            continue
        idea = ideas.get(index)
        if isinstance(check, StoredNumericCheck):
            verdict = readings.numeric[index]
            if verdict is None:
                marks.verdicts.append(CheckVerdict(index, "no_number"))
                marks.asks.append(Ask("value", index))
                continue
            marks.verdicts.append(
                CheckVerdict(index, verdict.outcome, verdict.cause, verdict.part, verdict.carried)
            )
            if verdict.is_accepted:
                marks.met.add(index)
                marks.reported[check.symbol] = _reported(verdict)
            elif verdict.is_miss:
                marks.wrong_numbers[check.symbol] = verdict
            else:
                marks.asks.append(Ask(_HALF_READ.get(verdict.outcome, "value"), index))
        elif isinstance(check, StoredSymbolicCheck):
            outcome: str = readings.symbolic[index]
            if outcome == "correct":
                marks.met.add(index)
            elif outcome == "wrong":
                marks.wrong_symbolic = True
            elif idea and idea.met:
                marks.met.add(index)
                outcome = "unverified"
            else:
                marks.asks.append(Ask("plain_form", index))
            marks.verdicts.append(CheckVerdict(index, outcome))
        elif idea:
            if idea.met:
                marks.met.add(index)
                marks.verdicts.append(CheckVerdict(index, "met"))
            else:
                marks.unmet_idea = True
                declared = {part.id for part in check.accept}
                part = idea.missing_part if idea.missing_part in declared else None
                marks.verdicts.append(CheckVerdict(index, "unmet", part=part))
    return marks


def _reported(verdict: NumericVerdict) -> ReportedValue:
    return ReportedValue(text=_written(verdict), value=str(verdict.value), unit=verdict.unit)


def _is_miss(kind: JudgeKind, marks: _Marks, *, progress: bool) -> bool:
    half_read = any(ask.what in _HALF_READ.values() for ask in marks.asks)
    if marks.wrong_numbers:
        return True
    if kind == "give_up":
        return not (progress or half_read)
    if marks.wrong_symbolic and not marks.met:
        return True
    unreadable = any(ask.what == "plain_form" for ask in marks.asks)
    return marks.unmet_idea and not (progress or half_read or unreadable)


def _answer_walkthrough(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult | None
) -> Transition:
    current = state.current
    assert current is not None
    turns = state.turns + 1
    kind: JudgeKind = judge.kind if judge else "answer"
    if judge:
        readings = _with_stated(state, script, readings, judge)
    if kind == "hint_request":  # there is no hint control at this stage
        kind = "question"
    marks = _mark_step(state, script, readings, judge)
    progress = bool(marks.met or readings.early)
    declined = kind in ("question", "off_topic")
    if declined and not progress:
        return Transition(
            state=state.model_copy(update={"turns": turns}),
            stage=WALKTHROUGH,
            kind="question" if kind == "question" else "decline",
        )

    miss = not declined and _is_miss(kind, marks, progress=progress)
    if not declined:
        for symbol, verdict in marks.wrong_numbers.items():
            # A carried slip is charged once; a wrong unit has no usable value.
            if verdict.outcome != "wrong_unit":
                marks.reported[symbol] = _reported(verdict)

    checks = script.steps[current].checks
    own = state.steps[current]
    met = marks.met | set(own.met)
    misses = own.misses + miss
    outcome = None
    if len(met) == len(checks):
        outcome = "hint" if own.hints else "own"
    elif miss and misses >= MISS_LIMIT:
        outcome = "shown"

    early = dict(state.early)
    for symbol, verdict in readings.early.items():
        early[symbol] = EarlyValue(**_reported(verdict).model_dump(), turn_index=turns)
    steps = list(state.steps)
    steps[current] = own.model_copy(
        update={
            "met": sorted(met),
            "misses": misses,
            "reported": marks.reported,
            "outcome": outcome,
            "retried": outcome in ("own", "hint") and own.misses > 0,
        }
    )
    done = list(state.done_steps)
    closed: tuple[int, ...] = ()
    entered = say_mistake = None
    position: int | None = current
    if outcome is not None:
        done.append(current)
        entered, say_mistake, skipped = _enter_next(script, steps, early, done)
        closed = (current, *skipped)
        position = entered

    new_state = state.model_copy(
        update={
            "current": position,
            "done_steps": done,
            "steps": steps,
            "early": early,
            "turns": turns,
        }
    )
    # A closed step, a question and a give-up that cost a try have nothing to ask for.
    silent = outcome is not None or declined or (miss and kind == "give_up")
    asks = () if silent else tuple(marks.asks)
    return Transition(
        state=new_state.model_copy(update={"summary": build_summary(new_state)}),
        stage=WALKTHROUGH,
        kind="ask" if asks and not miss else "feedback",
        miss=miss,
        verdicts=tuple(marks.verdicts),
        asks=asks,
        closed_steps=closed,
        entered_step=entered,
        say_mistake=say_mistake,
        completes=position is None,
    )


def _enter_next(
    script: StoredScript,
    steps: list[StepState],
    early: dict[str, EarlyValue],
    done: list[int],
) -> tuple[int | None, int | None, tuple[int, ...]]:
    """(the step now being worked, whose usual mistake to say, steps closed on the way).

    Updates ``steps``, ``early`` and ``done``: values given early satisfy their
    checks as their step is reached, and a step they cover in full is closed.
    """
    covered: list[int] = []
    for position, step in enumerate(script.steps):
        if position in done:
            continue
        own = steps[position]
        met = set(own.met)
        reported = dict(own.reported)
        for index, check in enumerate(step.checks):
            if isinstance(check, StoredNumericCheck) and check.symbol in early:
                value = early.pop(check.symbol)
                reported[check.symbol] = ReportedValue(**value.model_dump(exclude={"turn_index"}))
                met.add(index)
        update: dict[str, object] = {"met": sorted(met), "reported": reported}
        if len(met) == len(step.checks):
            steps[position] = own.model_copy(update={**update, "outcome": "own"})
            done.append(position)
            covered.append(position)
            continue
        say_mistake = None if own.mistake_said else position
        steps[position] = own.model_copy(update={**update, "mistake_said": True})
        return position, say_mistake, tuple(covered)
    return None, None, tuple(covered)
