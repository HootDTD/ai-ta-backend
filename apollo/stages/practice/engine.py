"""What one practice turn does, decided by code (contracts 6.5).

Pure: no database, no model call, no SymPy. The judge reads the message and
compares it with the saved value; code reads it too, only code can charge a try
(``numeric_cell``), and every transition is made here. Walkthrough and Guided
share one path; Coached, which has no step in play, is ``coached.py``.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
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
from apollo.stages.practice.formula_names import formula_names, mentions, safe_step_names
from apollo.stages.practice.state import (
    MAX_REASKS,
    MISS_LIMIT,
    TURN_LIMIT,
    Dropped,
    EarlyValue,
    PracticeState,
    ReportedValue,
    StepState,
    build_summary,
)
from apollo.stages.rounding import accept
from apollo.stages.script_schema import (
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    StoredSymbolicCheck,
    evaluation_inputs,
)
from apollo.stages.units import NO_DIMS, parse_unit

_LOG = logging.getLogger(__name__)

# A drop near the turn limit leaves this many turns at the lower stage.
_TURNS_AFTER_DROP = 10

Action = Literal["open", "answer", "hint", "more_help", "retry"]
RefusalCode = Literal["action_not_allowed", "practice_turn_conflict", "turn_limit_reached"]
JudgeKind = Literal["answer", "question", "give_up", "off_topic", "hint_request"]
TransitionKind = Literal[
    "open",
    "feedback",
    "question",
    "ask",
    "decline",
    "hint",
    "hint_offer",
    "drop_down",
    "plan",
    "unverifiable",
]
PlanVerdict = Literal["reaches", "fails", "unclear"]
AskWhat = Literal[
    "digits",
    "unit",
    "which_number",
    "value",
    "plain_form",
    "confirm",
    "explanation",
    "more",
    "reason",
    "which_step",
]
HintLevel = Literal["nudge", "formula", "step"]  # step: name and nudge, Coached
Offer = Literal["hint", "more_help"]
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
# "and a half", "one 1/2", "2 1/2".
_MIXED = (
    r"(?:\band\b|&)\s+(?:(?:a|an|one|two|three)\s+)?"
    r"(?:half\b|halves\b|third|quarter|fourth|fifth|\d+\s*/)"
    r"|(?:\b(?:one|two|three)|\d)\s+\d+\s*/\s*\d"
)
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
    its ``quote`` is "" when it does not point at the student's words. A
    "different" item that points at them but lost its ``number`` keeps it in
    ``disputed``, which can only charge."""

    check: int
    number: str
    unit: str = ""
    quote: str
    verdict: Said = "unclear"
    claimed: str | None = None
    disputed: str | None = None


class StepReason(_JudgeModel):
    """The student's words saying why, for one step. Coached only."""

    step: int
    quote: str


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
    plan_verdict: PlanVerdict | None = None
    plan_failing_quote: str | None = None
    plan_quote: str | None = None
    reasons: list[StepReason] = Field(default_factory=list)


@dataclass(frozen=True)
class Readings:
    """What code read in one message."""

    # Unmet numeric checks of the current step; None: no number here answers it.
    numeric: Mapping[int, NumericVerdict | None]
    symbolic: Mapping[int, SymbolicVerdict]  # unmet symbolic checks of the current step
    early: Mapping[str, NumericVerdict]  # results of later steps, by symbol
    bare: bool = False  # the whole message is one number with an optional unit
    names_formula: bool = False  # the message writes this step's formula name
    # Coached only: one reading per undone step, and what belongs to the whole message.
    by_step: Mapping[int, Readings] = field(default_factory=dict)
    named_symbols: frozenset[str] = frozenset()  # written as "<symbol> ="
    has_number: bool = False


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
    check: int | None  # None: about no particular check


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
    hint_given: HintLevel | None = None
    hint_step: int | None = None
    offer: Offer | None = None
    chose_formula: bool = False  # the judge's word only: it reveals no name
    plan: PlanVerdict | None = None
    plan_failing_quote: str | None = None
    step: int | None = None  # Coached: the step ``verdicts`` and ``asks`` are about
    wrong_value: bool = False  # Coached: wrong work no try is charged for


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
    if current is None:  # Coached; a finished attempt takes no turns
        from apollo.stages.practice.coached import read_coached  # it imports this module

        return read_coached(state, script, message)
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
    return Readings(
        numeric=numeric,
        symbolic=symbolic,
        early=early,
        bare=_is_bare(message),
        names_formula=any(mentions(message, name) for name in formula_names(step)),
    )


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
    """Numeric checks not yet satisfied, of every step not done."""
    return [
        _Open(position, index, check)
        for position, step in enumerate(script.steps)
        if position not in state.done_steps
        for index, check in enumerate(step.checks)
        if isinstance(check, StoredNumericCheck) and index not in state.steps[position].met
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
        taken |= {_written(v) for v in readings.early.values()}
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
        elif len(items) == 1 and (
            settled := _agreed(items[0], raw, check, read, taken)
            or _disputed(items[0], raw, read, taken)
        ):
            judged[index] = settled
            # Not added to ``answered``: a later check that states this value would
            # then read as wrong, and be charged, instead of as this one's.
            if settled.reading and numeric_cell(settled.reading, settled.said) == "accept":
                used.add(_written(settled.reading))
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
    text = _with_unit(number, unit)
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
    return _Judged(reading, "same", text)


def _disputed(
    item: StatedValue,
    raw: NumericVerdict | None,
    read: Callable[[str], NumericVerdict],
    taken: set[str],
) -> _Judged | None:
    """The judge's "different" charged on its own number: a wrong fraction, or a
    number in words, costs what a wrong plain number does.

    ``None`` leaves the free re-ask: code must read that number as a clear miss,
    and neither the message nor the quote as a right value.
    """
    number = item.disputed
    if number is None or not _reads(number) or not _restates(number, item.quote):
        return None
    if raw and (raw.is_accepted or raw.outcome == "too_coarse"):
        return None
    unit = item.unit.strip()
    text = _with_unit(number, unit)
    own = read(text)
    if numeric_cell(own, "different") != "charge" or _written(own) in taken:
        return None
    if read(item.quote).is_accepted:
        return None
    # A right number under a unit the student did not write is not their miss.
    if unit and _plain(unit) not in _plain(item.quote) and read(number).is_accepted:
        return None
    return _Judged(own, "different", text)


def _restates(number: str, quote: str) -> bool:
    """Whether ``number`` can be what the quote says: the judge must not report
    other digits than the student wrote. A quote all in words contradicts nothing,
    and a decimal may round a value in it, as "0.67" does "2/3"."""
    words, part = _NAMED.sub("", _plain(quote)), _plain(number)
    if not re.search(r"\d", words) or re.search(_whole(part), words):
        return True
    if not _PLAIN_NUMBER.fullmatch(part):  # "sqrt(3)" for "the square root of 3"
        return set(re.findall(r"\d+", part)) <= set(re.findall(r"\d+", words))
    values = [value for found in find_numbers(quote) for value, _ in found.readings]
    if constant := read_constant(quote):
        values.append(constant[0])
    return any(
        accept(value, written, quantum, Decimal(0))
        for found in find_numbers(number)
        # The finest reading only: "200" must not round "194" by its trailing zeros.
        for written, quantum in found.readings[:1]
        for value in values
    )


def _with_unit(number: str, unit: str) -> str:
    """The judge's number and unit as one text; it may repeat the unit in both."""
    return (number if number.endswith(unit) else f"{number} {unit}").strip()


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


def _is_piece(number: str, message: str) -> bool:
    """Whether ``number`` may be only a piece of what the student wrote: the message
    holds a mixed number, or ``number`` stands inside a calculation, as "1/2" does in
    "1 and a 1/2", "3 x 1/2" and "1/2 squared"."""
    said, part = _plain(message), re.escape(_plain(number))
    before = r"(?:\d\)?\s*(?:(?:[+*×·^&-]|x\b|times\b|plus\b|minus\b)\s*)?\(?|\bhalf of )"
    after = r"\)?\s*(?:[+*×·^]|-\s*\d|x\s*\d|squared\b|cubed\b|times\b|of\b)"
    pieces = (_MIXED, before + part, part + after)
    return any(re.search(pattern, said) for pattern in pieces)


def _checked(item: StatedValue, message: str) -> StatedValue:
    update: dict[str, object] = {}
    if not _is_transcribed(item, message):
        update = {"number": "", "verdict": "unclear"}
        if item.verdict == "different" and _points(item, message):
            if not _is_piece(item.number, message):
                update["disputed"] = item.number
    if item.verdict == "same":
        update |= {"claimed": item.number, "quote": item.quote if _points(item, message) else ""}
    return item.model_copy(update=update)


def verify_quotes(judge: JudgeResult, message: str) -> JudgeResult:
    """A judge's verdict stands only on what the student wrote; without that it is
    ``unclear``, which costs nothing. A "same" may still accept (``_agreed``)."""
    plan = judge.plan_verdict
    if plan == "reaches" and not _quoted(judge.plan_quote, message):
        plan = "unclear"
    failing = judge.plan_failing_quote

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
            "reasons": [item for item in judge.reasons if _quoted(item.quote, message)],
            "plan_verdict": plan,
            "plan_failing_quote": failing if _quoted(failing, message) else None,
        }
    )


def needs_judge(state: PracticeState, script: StoredScript, stage: int, readings: Readings) -> bool:
    """Whether code cannot decide this answer alone."""
    if stage == GUIDED:
        return _needs_judge_guided(state, script, readings)
    if stage == COACHED:  # the plan, the order and the reasons are all the judge's to read
        return True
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
    assert state.current is not None
    # Only the judge can find the reason in the student's words.
    return not state.steps[state.current].reason_ok or needs_judge(
        state, script, WALKTHROUGH, readings
    )


def decide(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    """The transition for a turn that ``refuse`` allowed.

    ``retry`` is decided as the action of the turn it re-runs. ``judge`` has
    been through ``verify_quotes``.
    """
    result = _transition(state, script, stage, action, readings, judge)
    free = not (result.miss or result.wrong_value)
    if judge and free and any(item.disputed for item in judge.stated):
        # A disputed number that costs nothing is as if it had never been read.
        stated = [item.model_copy(update={"disputed": None}) for item in judge.stated]
        judge = judge.model_copy(update={"stated": stated})
        result = _transition(state, script, stage, action, readings, judge)
    _LOG.info(
        "apollo_practice_decision stage=%s step=%s kind=%s miss=%s closed=%s",
        stage,
        state.current,
        result.kind,
        result.miss,
        list(result.closed_steps),
    )
    return result


def _transition(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    if action == "more_help":
        return _drop_down(state, script, stage)
    if stage == COACHED:
        from apollo.stages.practice.coached import decide_coached  # it imports this module

        return decide_coached(state, script, action, readings, judge)
    if action == "open":
        return _open_in_order(state, script, stage)
    if action == "answer" and readings is not None:
        return _answer_in_order(state, script, stage, readings, judge)
    if action == "hint" and stage == GUIDED:
        return _hint_guided(state)
    raise ValueError(f"stage {stage} has no transition for {action!r}")


def _open_in_order(state: PracticeState, script: StoredScript, stage: int) -> Transition:
    steps = list(state.steps)
    entered, say_mistake, closed = _enter_next(script, steps, {}, list(state.done_steps), stage)
    update: dict[str, object] = {"current": entered, "steps": steps}
    if stage == GUIDED:  # every name is listed from the start
        update["step_names"] = safe_step_names(script)
    return Transition(
        state=state.model_copy(update=update),
        stage=stage,
        kind="open",
        closed_steps=closed,
        entered_step=entered,
        say_mistake=say_mistake,
    )


def next_hint(step: StepState) -> HintLevel | None:
    """The Guided hint level still to give; a step that only owes a reason has none.

    A student who named the formula still has the nudge to ask for: a hint is what
    lets Hoot say which values go where.
    """
    if step.needs_reason:
        return None
    if not step.nudged:
        return "nudge"
    return None if step.formula_revealed else "formula"


def _with_hint(step: StepState, level: HintLevel) -> StepState:
    given = "formula_revealed" if level == "formula" else "nudged"
    return step.model_copy(update={given: True, "hints": step.hints + 1})


def _hint_guided(state: PracticeState) -> Transition:
    current = state.current
    assert current is not None
    level = next_hint(state.steps[current])
    steps = list(state.steps)
    hints_used = state.hints_used
    if level:
        steps[current] = _with_hint(steps[current], level)
        hints_used += 1
    return Transition(
        state=state.model_copy(
            update={"steps": steps, "hints_used": hints_used, "turns": state.turns + 1}
        ),
        stage=GUIDED,
        kind="hint" if level else "hint_offer",
        hint_given=level,
        hint_step=current if level else None,
        offer=None if level else "more_help",
    )


def _drop_down(state: PracticeState, script: StoredScript, stage: int) -> Transition:
    """ "I need more help": one stage down, from the first step not done."""
    lower = max(stage - 1, WALKTHROUGH)
    done = list(state.done_steps)
    target = next(position for position in range(len(state.steps)) if position not in done)
    steps = [
        step
        if position in done
        # A slip at the higher stage must not show the line on the next one, and
        # the recap still counts it.
        else step.model_copy(
            update={"misses": 0, "reasks": 0, "retried": step.retried or step.misses > 0}
        )
        for position, step in enumerate(state.steps)
    ]
    early = dict(state.early)
    entered, say_mistake, closed = _enter_next(script, steps, early, done, lower)
    new_state = state.model_copy(
        update={
            "current": entered,
            "done_steps": done,
            "steps": steps,
            "early": early,
            "turns": min(state.turns + 1, TURN_LIMIT - _TURNS_AFTER_DROP),
            "dropped": [
                *state.dropped,
                Dropped.model_validate({"from": stage, "to": lower, "at_step": target}),
            ],
        }
    )
    return Transition(
        state=new_state.model_copy(update={"summary": build_summary(new_state)}),
        stage=lower,
        kind="drop_down",
        closed_steps=closed,
        entered_step=entered,
        say_mistake=say_mistake,
        completes=entered is None,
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
    numbers: Mapping[int, _Judged] = field(default_factory=dict)  # as judged, by check


def _mark_step(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult | None
) -> _Marks:
    assert state.current is not None
    own = state.steps[state.current]
    ideas = {item.check: item for item in judge.idea} if judge else {}
    numbers = _judged_numbers(state, script, readings, judge)
    marks = _Marks(set(), dict(own.reported), [], [], [], {}, numbers=numbers)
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


def _keep_wrong(reported: dict[str, ReportedValue], wrong: Mapping[str, NumericVerdict]) -> None:
    """A carried slip is charged once; a wrong unit has no usable value."""
    for symbol, verdict in wrong.items():
        if verdict.outcome != "wrong_unit":
            reported[symbol] = _reported(verdict)


def _closed(step: StepState, *, own_route: bool = False) -> StepState:
    """``step`` finished by the student, never shown."""
    return step.model_copy(
        update={
            "outcome": "hint" if step.hints else "own",
            "retried": step.retried or step.misses > 0,
            "needs_reason": False,
            "own_route": own_route,
        }
    )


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


def _answer_in_order(
    state: PracticeState,
    script: StoredScript,
    stage: int,
    readings: Readings,
    judge: JudgeResult | None,
) -> Transition:
    """An answer at Walkthrough or Guided, where one step is in play."""
    current = state.current
    assert current is not None
    turns = state.turns + 1
    guided = stage == GUIDED
    kind: JudgeKind = judge.kind if judge else "answer"
    if kind == "hint_request" and not guided:  # there is no hint control at this stage
        kind = "question"
    marks = _mark_step(state, script, readings, judge)
    checks = script.steps[current].checks
    own = state.steps[current]
    met = marks.met | set(own.met)
    # An explanation the judge accepted for an idea check is the reason too.
    reason_ok = own.reason_ok or (
        guided
        and judge is not None
        and (judge.gave_reason or any(isinstance(checks[i], StoredIdeaCheck) for i in met))
    )
    revealed = own.formula_revealed or (guided and readings.names_formula)
    chose_formula = guided and judge is not None and judge.named_formula
    progress = bool(marks.met or readings.early)
    declined = kind in ("question", "off_topic", "hint_request")
    # A question that holds the reason a finished step owed still closes it.
    if declined and not progress and not (reason_ok and len(met) == len(checks)):
        steps = list(state.steps)
        steps[current] = own.model_copy(
            update={"reason_ok": reason_ok, "formula_revealed": revealed}
        )
        asked_hint = kind == "hint_request"
        return Transition(
            state=state.model_copy(update={"turns": turns, "steps": steps}),
            stage=stage,
            kind="hint_offer" if asked_hint else "question" if kind == "question" else "decline",
            offer=("hint" if next_hint(steps[current]) else "more_help") if asked_hint else None,
            chose_formula=chose_formula,
        )

    closing = reason_ok and len(met) == len(checks)  # the step is complete: nothing to charge
    miss = not (declined or closing) and _is_miss(kind, marks, progress=progress)
    if not declined:
        _keep_wrong(marks.reported, marks.wrong_numbers)

    misses = own.misses + miss
    all_met = len(met) == len(checks)
    answered = miss or progress or reason_ok != own.reason_ok  # a new reason answers too
    stuck = kind == "answer" and not answered and bool(marks.asks)
    reasks = own.reasks
    if kind == "answer" and answered:
        reasks = 0
    outcome = None
    if all_met and (reason_ok or not guided):
        outcome = "hint" if own.hints else "own"
    elif miss and misses >= MISS_LIMIT:
        outcome = "shown"
    elif stuck and reasks >= MAX_REASKS:
        outcome = "shown"  # asking again is not working; no try is charged for it
    elif stuck:
        reasks += 1
    needs_reason = all_met and outcome is None
    stepped = own.model_copy(
        update={
            "met": sorted(met),
            "misses": misses,
            "reasks": reasks,
            "reported": marks.reported,
            "reason_ok": reason_ok,
            "needs_reason": needs_reason,
            "formula_revealed": revealed,
            "outcome": outcome,
            "retried": own.retried
            if outcome is None
            else outcome != "shown" and (own.retried or own.misses > 0),
        }
    )

    hint = say_now = None
    hints_used = state.hints_used
    if guided and miss:
        # A miss gives no hint once the formula is named; the student may ask.
        if outcome is None and not stepped.formula_revealed and (hint := next_hint(stepped)):
            stepped = _with_hint(stepped, hint)
            hints_used += 1
        if not stepped.mistake_said:
            say_now = current
            stepped = stepped.model_copy(update={"mistake_said": True})

    early = dict(state.early)
    for symbol, verdict in readings.early.items():
        early[symbol] = EarlyValue(**_reported(verdict).model_dump(), turn_index=turns)
    steps = list(state.steps)
    steps[current] = stepped
    done = list(state.done_steps)
    closed: tuple[int, ...] = ()
    entered = say_mistake = None
    position: int | None = current
    if outcome is not None:
        done.append(current)
        entered, say_mistake, skipped = _enter_next(script, steps, early, done, stage)
        closed = (current, *skipped)
        position = entered

    new_state = state.model_copy(
        update={
            "current": position,
            "done_steps": done,
            "steps": steps,
            "early": early,
            "turns": turns,
            "hints_used": hints_used,
        }
    )
    gave_up = miss and kind == "give_up"
    asks: tuple[Ask, ...] = ()
    if needs_reason and not miss:
        asks = (Ask("reason", len(checks) - 1),)
    # A closed step, a question and a give-up that cost a try have nothing to ask for.
    elif not (outcome is not None or declined or gave_up):
        asks = tuple(marks.asks)
    offer: Offer | None = None
    if guided and gave_up and position is not None:
        offer = "hint" if next_hint(steps[position]) else "more_help"
    return Transition(
        state=new_state.model_copy(update={"summary": build_summary(new_state)}),
        stage=stage,
        kind="ask" if asks and not miss else "feedback",
        miss=miss,
        verdicts=tuple(marks.verdicts),
        asks=asks,
        cells=tuple(marks.cells),
        closed_steps=closed,
        entered_step=entered,
        say_mistake=say_mistake if say_now is None else say_now,
        completes=position is None,
        hint_given=hint,
        hint_step=current if hint else None,
        offer=offer,
        chose_formula=chose_formula,
    )


def _enter_next(
    script: StoredScript,
    steps: list[StepState],
    early: dict[str, EarlyValue],
    done: list[int],
    stage: int,
) -> tuple[int | None, int | None, tuple[int, ...]]:
    """(the step now being worked, whose usual mistake to say, steps closed on the way).

    Updates ``steps``, ``early`` and ``done``: values given early satisfy their
    checks as their step is reached, and a step they cover in full is closed,
    from Guided up only if its reason is already given.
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
        all_met = len(met) == len(step.checks)
        closes = all_met and (stage == WALKTHROUGH or own.reason_ok)
        update: dict[str, object] = {
            "met": sorted(met),
            "reported": reported,
            "needs_reason": all_met and not closes,
        }
        if closes:
            steps[position] = _closed(own.model_copy(update=update))
            done.append(position)
            covered.append(position)
            continue
        say_mistake = None
        if stage == WALKTHROUGH:  # the other stages say it on the first miss
            say_mistake = None if own.mistake_said else position
            update["mistake_said"] = True
        steps[position] = own.model_copy(update=update)
        return position, say_mistake, tuple(covered)
    return None, None, tuple(covered)
