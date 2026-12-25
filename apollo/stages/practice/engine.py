"""What one practice turn does, decided by code (contracts 6.5).

Pure: no database, no model call, no SymPy. The judge reads the message and
compares it with the saved value; code reads it too, only code can charge a try
(``numeric_cell``), and every transition is made here. Stage 1 only; stages 2 and 3 are the plug points
``_needs_judge_*`` and ``_decide_*``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import partial
from typing import Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from apollo.stages.exprread import read_constant
from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.numeric_verdict import (
    NumericVerdict,
    SymbolicVerdict,
    judge_numeric,
    judge_symbolic,
)
from apollo.stages.numparse import find_numbers, prepare, spelled
from apollo.stages.practice.state import (
    MAX_REASKS,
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
from apollo.stages.units import NO_DIMS, parse_unit

_LOG = logging.getLogger(__name__)

Action = Literal["open", "answer", "hint", "more_help", "retry"]
RefusalCode = Literal["action_not_allowed", "practice_turn_conflict", "turn_limit_reached"]
JudgeKind = Literal["answer", "question", "give_up", "off_topic", "hint_request"]
TransitionKind = Literal["open", "feedback", "question", "ask", "decline"]
AskWhat = Literal[
    "digits", "unit", "which_number", "value", "plain_form", "confirm", "explanation", "more"
]
Said = Literal["same", "different", "unclear"]
Cell = Literal["accept", "charge", "digits", "reask"]

# A number code could not read in full. It is asked again and never a miss.
_HALF_READ: Mapping[str, AskWhat] = {
    "too_coarse": "digits",
    "unit_unknown": "unit",
    "ambiguous": "which_number",
}
# Readings code cannot decide; a judge's "same" is enough for these.
_UNREAD = frozenset({"no_number", "unit_unknown", "ambiguous"})
# Asks after which the step was not read as answered one way or the other.
_UNSETTLED: frozenset[AskWhat] = frozenset({*_HALF_READ.values(), "confirm"})
_PLAIN_NUMBER = re.compile(r"[-+]?(?:\d[\d,]*(?:\.\d+)?|\.\d+)(?:e[-+]?\d+)?")
# "P2 =": a name, not the writing of a unit.
_NAMED = re.compile(r"[a-z]+_?\d*\s*[=≈]")
_UNIT_TEXT = re.compile(r"[a-z%$€£°µμω]")
_QUOTE_MARKS = str.maketrans(
    {**dict.fromkeys("‘’ʼ′", "'"), **dict.fromkeys("“”", '"'), **dict.fromkeys("‐‑‒–—―−", "-")}
)


class _JudgeModel(BaseModel):
    model_config = ConfigDict(frozen=True)


class IdeaJudgement(_JudgeModel):
    check: int  # index among the current step's checks
    verdict: Literal["right", "partly", "wrong", "unclear"] = "unclear"
    missing_part: str | None = None
    evidence_quote: str = ""


class StatedValue(_JudgeModel):
    """What the student wrote for a numeric check, as the judge transcribed it, and
    how the judge says it compares with the saved value. ``number`` is "" once the
    quote has failed, and code then reads the raw message. After ``verify_quotes``
    a "same" item also keeps its number in ``claimed``, which can only accept, and
    its ``quote`` is "" when it does not point at the student's words."""

    check: int
    number: str
    unit: str = ""
    quote: str
    verdict: Said = "unclear"
    claimed: str | None = None


class JudgeResult(_JudgeModel):
    """The judge's answer. It is read by code only, never by the reply writer."""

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
    bare: bool = False  # the whole message is one number with an optional unit


class _Judged(NamedTuple):
    """A numeric check's reading, the judge's comparison, and the value as written."""

    reading: NumericVerdict | None
    said: Said | None
    text: str
    heard: bool = True  # False when ``said`` is code's own, taking a right value as confirmed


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
class NumericCell:
    """How one numeric check was decided. No student text and no value."""

    check: int
    code: str | None
    said: Said | None
    cell: Cell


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
    cells: tuple[NumericCell, ...] = ()  # one per open numeric check, for the log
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
    return Readings(numeric=numeric, symbolic=symbolic, early=early, bare=_is_bare(message))


def _is_bare(message: str) -> bool:
    """Whether the message is one number, its unit if any, and nothing else."""
    numbers = find_numbers(message)
    if len(numbers) != 1:
        return False
    number, text = numbers[0], prepare(message)
    after = text[number.end :].lstrip()
    if number.unit_text and not number.percent:
        after = after.removeprefix(number.unit_text)
    return not (text[: number.start] + after).strip(" \t\n.!$")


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


def numeric_cell(reading: NumericVerdict | None, said: Said | None) -> Cell:
    """What a numeric check comes to. Only ``charge`` costs a try, and it needs both
    code and the judge; every disagreement is a free re-ask."""
    if reading is not None and reading.outcome == "too_coarse":
        return "digits"
    unread = reading is None or reading.outcome in _UNREAD
    accepted = reading is not None and reading.is_accepted
    if said == "same" and (accepted or unread):
        return "accept"
    # The judge compares with the saved value, which a value worked out from the
    # student's own earlier slip cannot match. Code proved that one.
    if said == "different" and accepted and reading is not None and reading.carried:
        return "accept"
    if said == "different" and reading is not None and reading.is_miss:
        return "charge"
    return "reask"


def _judged_numbers(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult | None
) -> dict[int, _Judged]:
    """Code's reading of each open numeric check, on the judge's transcription where
    there is one, else on the raw message.

    With no judge a right value is taken as confirmed and nothing can be charged.
    """
    current = state.current
    assert current is not None
    step = script.steps[current]
    unmet = _unmet_numeric(state, script)
    values = _student_values(state)
    raw_accepted = {i: v for i, v in readings.numeric.items() if v and v.is_accepted}
    for index, verdict in raw_accepted.items():
        check = step.checks[index]
        assert isinstance(check, StoredNumericCheck)
        if verdict.value is not None:
            values[check.symbol] = verdict.value
    used = _used_numbers(state, script)
    answered = set(readings.early)
    judged: dict[int, _Judged] = {}
    for index, raw in readings.numeric.items():
        check = step.checks[index]
        assert isinstance(check, StoredNumericCheck)
        items = [item for item in judge.stated if item.check == index] if judge else []
        text = _written(raw) if raw else ""
        read = partial(
            judge_numeric,
            check=check,
            inputs=evaluation_inputs(step, index),
            reported=values,
            later=[o.check for o in unmet if o.check.symbol not in answered | {check.symbol}],
        )
        # A number that satisfied another check is not this check's answer.
        taken = used | {_written(v) for i, v in raw_accepted.items() if i != index}
        if raw and raw.is_accepted and (readings.bare or judge is None):
            judged[index] = _Judged(raw, "same", text, heard=False)
        elif len(items) != 1:
            judged[index] = _Judged(raw, "unclear" if items else None, text)
        elif not items[0].number:
            judged[index] = _Judged(raw, items[0].verdict, text)
        else:
            text = f"{items[0].number} {items[0].unit}".strip()
            verdict = read(text)
            heard_as: Said = "unclear" if _written(verdict) in taken else items[0].verdict
            judged[index] = _Judged(verdict, heard_as, text)
        reading, said = judged[index].reading, judged[index].said
        if reading and numeric_cell(reading, said) == "accept":
            answered.add(check.symbol)
            used.add(_written(reading))
        elif len(items) == 1 and (agreed := _agreed(items[0], raw, check, read, taken)):
            judged[index] = agreed
            # Not added to ``answered``: a later check that states this value would
            # then read as wrong, and be charged, instead of as this one's.
            if agreed.reading and numeric_cell(agreed.reading, "same") == "accept":
                used.add(_written(agreed.reading))
    return judged


def _agreed(
    item: StatedValue,
    raw: NumericVerdict | None,
    check: StoredNumericCheck,
    read: Callable[[str], NumericVerdict],
    taken: set[str],
) -> _Judged | None:
    """The judge's "same" taken at its word, unless code can show it is not so.

    ``None`` leaves the check as the verified transcription has it, so nothing
    here can cost a try.
    """
    number = item.claimed
    if number is None:
        return None
    unit = item.unit.strip()
    text = number if number.endswith(unit) else f"{number} {unit}"
    right = raw if raw and raw.is_accepted else None
    reading = right
    if _reads(number):
        own = read(text)
        if numeric_cell(own, "same") == "reask" or _written(own) in taken:
            return None
        if item.quote:
            reading = own
    elif _measures_something_else(unit, check):
        return None
    if not item.quote and right is None:
        return None
    if reading and _written(reading) in taken:
        return None
    return _Judged(reading, "same", text.strip())


def _reads(number: str) -> bool:
    """Whether code reads the whole of ``number``: a decimal, a/b or a closed form."""
    return (
        _PLAIN_NUMBER.fullmatch(_plain(number)) is not None
        or _is_bare(number)
        or read_constant(number) is not None
    )


def _measures_something_else(unit: str, check: StoredNumericCheck) -> bool:
    """For a number code cannot read: whether it can still tell the unit is wrong."""
    written, expected = parse_unit(unit), parse_unit(check.unit or "")
    # No dimension is a scale word or a percent, which may stand beside any unit.
    if written is None or expected is None:
        return False
    return written.dims not in (NO_DIMS, expected.dims)


def _student_values(state: PracticeState) -> dict[str, Decimal]:
    reported = [(symbol, item) for step in state.steps for symbol, item in step.reported.items()]
    reported += state.early.items()
    return {symbol: Decimal(item.value) for symbol, item in reported if item.value is not None}


def _written(verdict: NumericVerdict) -> str:
    return f"{verdict.written} {verdict.unit or ''}".strip()


def _names(prepared: str, symbol: str) -> bool:
    """Whether the message writes ``<symbol> =``, spelled as ``numparse`` reads it."""
    name = spelled(symbol)
    pattern = rf"(?<![A-Za-z0-9_]){name}\s*[=≈]"
    return bool(name) and re.search(pattern, prepared, flags=re.IGNORECASE) is not None


def _plain(text: str) -> str:
    """Case, apostrophes, dashes, spacing and thousands separators levelled, for
    comparing a quote."""
    words = " ".join(text.translate(_QUOTE_MARKS).casefold().split())
    return re.sub(r"(?<=\d)[, ](?=\d{3}(?!\d))", "", words)


def _whole(part: str) -> str:
    """A pattern for ``part`` that does not start or end inside a number."""
    before = r"(?<![\d.,/\-])" if part[0] in "0123456789." else ""
    after = r"(?![.,]?\d|e[-+]?\d|\s?/\s?\d|\s?[x*×]\s?10)" if part[-1].isdigit() else ""
    return before + re.escape(part) + after


def _quoted(quote: str | None, message: str) -> bool:
    said, words = _plain(message), _plain(quote or "")
    return bool(words) and re.search(_whole(words), said) is not None


def _points(item: StatedValue, message: str) -> bool:
    """Whether the message holds the quote, and the quote backs any unit."""
    if not _quoted(item.quote, message):
        return False
    words, number = _NAMED.sub("", _plain(item.quote)), _plain(item.number)
    # A number given in the student's own words may hold the unit: leave it there.
    if _PLAIN_NUMBER.fullmatch(number):
        words = words.replace(number, "", 1)
    return not item.unit.strip() or _UNIT_TEXT.search(words) is not None


def _is_transcribed(item: StatedValue, message: str) -> bool:
    """Whether the item points at the message and its number is a plain one that
    does not contradict the quote's digits. Only such a number can cost a try.

    The quote need not hold digits at all: the number may be written in words.
    """
    number = _plain(item.number)
    if not (_points(item, message) and _PLAIN_NUMBER.fullmatch(number)):
        return False
    words = _NAMED.sub("", _plain(item.quote))
    return not re.search(r"\d", words) or re.search(_whole(number), words) is not None


def _checked(item: StatedValue, message: str) -> StatedValue:
    update: dict[str, object] = {}
    if not _is_transcribed(item, message):
        update = {"number": "", "verdict": "unclear"}
    if item.verdict == "same":
        update |= {"claimed": item.number, "quote": item.quote if _points(item, message) else ""}
    return item.model_copy(update=update)


def verify_quotes(judge: JudgeResult, message: str) -> JudgeResult:
    """A judge's verdict stands only on what the student wrote; without that it is
    ``unclear``, which costs nothing. A "same" may still accept (``_agreed``)."""
    return judge.model_copy(
        update={
            "idea": [
                item
                if _quoted(item.evidence_quote, message)
                else item.model_copy(update={"verdict": "unclear"})
                for item in judge.idea
            ],
            "stated": [_checked(item, message) for item in judge.stated],
            "gave_reason": judge.gave_reason and _quoted(judge.reason_quote, message),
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
    open_words = any(
        isinstance(check, StoredIdeaCheck | StoredSymbolicCheck) and index not in met
        for index, check in enumerate(script.steps[state.current].checks)
    )
    # A lone right number is the one answer code accepts by itself.
    right = any(v is not None and v.is_accepted for v in readings.numeric.values())
    return open_words or not (readings.bare and right)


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
    cells: list[NumericCell]
    wrong_numbers: dict[str, NumericVerdict]  # by symbol
    wrong_symbolic: bool = False
    unmet_idea: bool = False


def _mark_step(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult | None
) -> _Marks:
    assert state.current is not None
    own = state.steps[state.current]
    ideas = {item.check: item for item in judge.idea} if judge else {}
    numbers = _judged_numbers(state, script, readings, judge)
    marks = _Marks(set(), dict(own.reported), [], [], [], {})
    for index, check in enumerate(script.steps[state.current].checks):
        if index in own.met:
            continue
        idea = ideas.get(index)
        if isinstance(check, StoredNumericCheck):
            _mark_number(marks, index, check, numbers[index])
        elif isinstance(check, StoredSymbolicCheck):
            outcome: str = readings.symbolic[index]
            if outcome == "correct":
                marks.met.add(index)
            elif outcome == "wrong":
                marks.wrong_symbolic = True
            elif idea and idea.verdict == "right":
                marks.met.add(index)
                outcome = "unverified"
            else:
                marks.asks.append(Ask("plain_form", index))
            marks.verdicts.append(CheckVerdict(index, outcome))
        else:
            _mark_idea(marks, index, check, idea)
    return marks


def _mark_number(marks: _Marks, index: int, check: StoredNumericCheck, judged: _Judged) -> None:
    reading, said, text, heard = judged
    cell = numeric_cell(reading, said)
    code = reading.outcome if reading else None
    marks.cells.append(NumericCell(index, code, said if heard else None, cell))
    if cell == "accept":
        marks.met.add(index)
        read = reading if reading and reading.is_accepted else None
        marks.reported[check.symbol] = (
            _reported(read) if read else ReportedValue(text=text, value=None, unit=check.unit)
        )
        marks.verdicts.append(
            CheckVerdict(index, read.outcome, carried=read.carried)
            if read
            else CheckVerdict(index, "correct")
        )
        return
    what: AskWhat
    outcome: str
    if cell == "charge":
        assert reading is not None
        marks.wrong_numbers[check.symbol] = reading
        marks.verdicts.append(
            CheckVerdict(index, reading.outcome, reading.cause, reading.part, reading.carried)
        )
        return
    if reading is None or reading.outcome == "no_number":
        # Nothing was read; with no comparison either, the value is simply missing.
        outcome, what = "no_number", "value" if said is None else "confirm"
    elif cell == "digits" or reading.outcome in _UNREAD | {"early"}:
        outcome, what = reading.outcome, _HALF_READ.get(reading.outcome, "value")
    else:  # code and the judge disagree, so the writer is told neither side
        outcome, what = "ask_again", "confirm"
    marks.verdicts.append(CheckVerdict(index, outcome))
    marks.asks.append(Ask(what, index))


def _mark_idea(
    marks: _Marks, index: int, check: StoredIdeaCheck, idea: IdeaJudgement | None
) -> None:
    declared = {part.id for part in check.accept}
    part = idea.missing_part if idea and idea.missing_part in declared else None
    verdict = idea.verdict if idea else "unclear"
    if verdict == "right":
        marks.met.add(index)
        marks.verdicts.append(CheckVerdict(index, "met"))
    elif verdict == "wrong":
        marks.unmet_idea = True
        marks.verdicts.append(CheckVerdict(index, "unmet", part=part))
    elif verdict == "partly":
        marks.asks.append(Ask("more", index))
        marks.verdicts.append(CheckVerdict(index, "partly", part=part))
    else:
        marks.asks.append(Ask("explanation", index))
        marks.verdicts.append(CheckVerdict(index, "unclear"))


def _reported(verdict: NumericVerdict) -> ReportedValue:
    value = None if verdict.value is None else str(verdict.value)
    return ReportedValue(text=_written(verdict), value=value, unit=verdict.unit)


def _is_miss(kind: JudgeKind, marks: _Marks, *, progress: bool) -> bool:
    half_read = any(ask.what in _UNSETTLED for ask in marks.asks)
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
    stuck = kind == "answer" and not (miss or progress) and bool(marks.asks)
    reasks = own.reasks
    if kind == "answer" and (miss or progress):
        reasks = 0
    outcome = None
    if len(met) == len(checks):
        outcome = "hint" if own.hints else "own"
    elif miss and misses >= MISS_LIMIT:
        outcome = "shown"
    elif stuck and reasks >= MAX_REASKS:
        outcome = "shown"  # asking again is not working; no try is charged for it
    elif stuck:
        reasks += 1

    early = dict(state.early)
    for symbol, verdict in readings.early.items():
        early[symbol] = EarlyValue(**_reported(verdict).model_dump(), turn_index=turns)
    steps = list(state.steps)
    steps[current] = own.model_copy(
        update={
            "met": sorted(met),
            "misses": misses,
            "reasks": reasks,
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
        cells=tuple(marks.cells),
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
