"""Whether text about to reach the student gives away a value of an open step, or names
a formula before it is earned (contracts 6.7).

Pure code. It reads number by number and never asks ``judge_numeric`` about a
whole reply: a half-read number is no miss for a student, yet still shows the value.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, localcontext
from typing import Any

from apollo.stages.exprread import read_constant
from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.numeric_verdict import judge_symbolic
from apollo.stages.numparse import (
    MAX_TEXT_CHARS,
    NumberReading,
    find_numbers,
    prepare,
    spelled,
)
from apollo.stages.practice.formula_names import formula_names, mentions
from apollo.stages.practice.state import PracticeState
from apollo.stages.rounding import accept, is_too_coarse
from apollo.stages.safe_expr import as_decimal
from apollo.stages.script_schema import (
    ProblemFacts,
    StoredCheck,
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    StoredSymbolicCheck,
)
from apollo.stages.units import NO_DIMS, Unit, conversion_factor, parse_unit

_LOG = logging.getLogger(__name__)

TOKEN_RUN = 8

# Script text names things "good 1", "step 2"; a bare digit there is not an answer.
_LABEL_BEFORE = re.compile(
    r"\b(?:good|step|bundle|section|point|part|case|type|period|equation|figure|table|page|line)\s+$",
    re.IGNORECASE,
)
_LINE_START = re.compile(r"(?:^|\n)\s*$")
_LIST_MARK = re.compile(r"[.)](?:\s|$)")
# A retrieved source's marker carries a page or section number.
_MARKER = re.compile(r"\[[^\[\]]*(?:p\.\s*\d+|§\s*[\w.]+)\]")
SOURCE_ID = re.compile(r"\bS\d+\b")
SOURCE_REFERENCE = re.compile(r"\[\s*S\d+(?:\s*[,;]\s*S\d+)*\s*\]")

# A stretch that can be one closed form ("sqrt(392.4)", "pi/16").
_CLOSED_MARK = (
    r"(?<![A-Za-z])(?:pi|π|sqrt|ln|log|exp|arcsin|arccos|arctan|sin|cos|tan)(?![A-Za-z])|√"
)
_CLOSED_SPAN = re.compile(rf"(?:{_CLOSED_MARK}|(?<![A-Za-z])e(?=\^)|[\d.\s+\-*/^()|])+")

_MATH_SPAN = re.compile(r"\$\$(.+?)\$\$|\$([^$\n]+)\$|\\\((.+?)\\\)|\\\[(.+?)\\\]", re.DOTALL)
_CLAUSE_END = re.compile(r"\n|;|(?<=[.!?])\s")
# Where the expression after "=" may stop: punctuation, or a word of prose.
# "dx" and function names are not prose.
_EXPRESSION_END = re.compile(
    r"[,.:?!](?=\s|$)"
    r"|\s(?=(?!(?:d[a-z]|ln|log|sin|cos|tan|exp|sqrt|pi|arcsin|arccos|arctan)\b)[A-Za-z]{2,}\b)"
)

_TOKEN = re.compile(r"\\?[A-Za-z]+|\d+|[^\sA-Za-z\d\\$]")


@dataclass(frozen=True)
class OpenCheck:
    step: int
    check: StoredCheck


@dataclass(frozen=True)
class WithheldFormula:
    name: str
    display: str | None


@dataclass(frozen=True)
class UnearnedStep:
    name: str
    instruction: str


@dataclass(frozen=True)
class Given:
    """A given of the step in play: which term it goes into is a hint's to tell."""

    symbol: str
    value: Decimal
    unit: Unit | None


@dataclass(frozen=True)
class LeakContext:
    """``writer_text`` is the plain text sent to the reply writer this turn."""

    open_checks: tuple[OpenCheck, ...]
    given: frozenset[Decimal]  # numbers the student can already see, as written
    closed: frozenset[Decimal]  # results of closed steps, which Hoot may round
    problem_text: str
    student_text: str = ""
    writer_text: str = ""
    # Guided and Coached only; empty at Walkthrough.
    withheld_names: tuple[str, ...] = ()
    withheld_formulas: tuple[WithheldFormula, ...] = ()
    unearned_steps: tuple[UnearnedStep, ...] = ()  # Coached without a hint this turn
    unplaced: tuple[Given, ...] = ()  # Guided, before a hint on the step in play


def leak_context(
    script: StoredScript,
    state: PracticeState,
    *,
    stage: int,
    problem: ProblemFacts,
    student_text: str = "",
    writer_text: str = "",
    withhold_answer: bool = False,
    hinted_step: int | None = None,
    shown_steps: Sequence[int] = (),
) -> LeakContext:
    """What is withheld and what may be said, given ``state`` after this turn's transition.

    ``withhold_answer`` keeps the final answer withheld even once its step is closed.
    ``hinted_step`` is the step a hint of this turn names. ``shown_steps`` closed
    this turn: their worked lines may be quoted, so their inputs are free to place.

    ``student_text`` is the caller's choice and exempts what it holds: in Guided the
    student's messages of the current step, in Coached every message of the attempt,
    so there a name the student wrote anywhere in this attempt may be said.
    """
    done = set(state.done_steps)
    revealed = set(done)
    if stage == WALKTHROUGH and state.current is not None:
        revealed.add(state.current)

    open_checks: list[OpenCheck] = []
    closed: set[Decimal] = set()
    for position, step in enumerate(script.steps):
        for check in step.checks:
            is_answer = withhold_answer and getattr(check, "symbol", None) == script.answer.symbol
            if position not in done or is_answer:
                open_checks.append(OpenCheck(position, check))
            elif isinstance(check, StoredNumericCheck):
                closed.add(Decimal(check.expected_value))

    given = {Decimal(str(value)) for value in problem.given_values.values()}
    given |= {Decimal(constant.value) for constant in script.constants}
    given |= {
        Decimal(item.value) for position in revealed for item in script.steps[position].inputs
    }
    for text in (problem.problem_text, student_text):
        given |= {value for number in find_numbers(text) for value, _ in number.readings}

    names: tuple[str, ...] = ()
    formulas: tuple[WithheldFormula, ...] = ()
    unearned: tuple[UnearnedStep, ...] = ()
    if stage in (GUIDED, COACHED):
        names, formulas = _withheld_formulas(script, state, (problem.problem_text, student_text))
    if stage == COACHED and hinted_step is None:
        unearned = tuple(
            UnearnedStep(step.name, step.instruction)
            for position, step in enumerate(script.steps)
            if position not in done
        )

    unplaced: tuple[Given, ...] = ()
    if stage == GUIDED:
        unplaced = _unplaced(script, state, problem, student_text, shown_steps)

    return LeakContext(
        unplaced=unplaced,
        open_checks=tuple(open_checks),
        given=frozenset(given),
        closed=frozenset(closed),
        problem_text=problem.problem_text,
        student_text=student_text,
        writer_text=writer_text,
        withheld_names=names,
        withheld_formulas=formulas,
        unearned_steps=unearned,
    )


def _unplaced(
    script: StoredScript,
    state: PracticeState,
    problem: ProblemFacts,
    student_text: str,
    shown_steps: Sequence[int],
) -> tuple[Given, ...]:
    """The givens of the step in play that Hoot may not yet put into its terms.

    Free: an earlier step's result, a value the student typed, and one the problem
    statement itself places.
    """
    if state.current is None:
        return ()
    own = state.steps[state.current]
    if own.hints or own.needs_reason:
        return ()
    givens = tuple(
        Given(item.symbol, Decimal(item.value), parse_unit(item.unit) if item.unit else None)
        for item in script.steps[state.current].inputs
        if item.source.kind != "step"
    )
    free = {value for number in find_numbers(student_text) for value, _ in number.readings}
    free |= _placed(problem.problem_text, givens)
    free |= {Decimal(item.value) for n in shown_steps for item in script.steps[n].inputs}
    return tuple(given for given in givens if given.value not in free)


def _placed(text: str, givens: Sequence[Given]) -> set[Decimal]:
    """The givens ``text`` pairs with a term, where code can tell: "v1 = 2", "2 m/s
    for v1", or a number put into an equation or a calculation."""
    placed: set[Decimal] = set()
    if not givens:
        return placed
    for match in _MATH_SPAN.finditer(text):
        span = prepare(next(group for group in match.groups() if group))
        numbers = find_numbers(span)
        found = {g.value for g in givens if any(_is_given(n, g) for n in numbers)}
        if len(found) > 1 or (found and ("=" in span or "≈" in span)):
            placed |= found
    prepared = prepare(text)
    for number in find_numbers(text):
        before, after = _before(number, prepared), prepared[number.end :]
        for given in givens:
            name = spelled(given.symbol)
            if _is_given(number, given) and (
                re.search(rf"(?<![A-Za-z0-9_]){name}\s*(?:is|[=≈:])$", before, re.IGNORECASE)
                or re.match(
                    rf"[^.;,\n]{{0,16}}?\b(?:for|as|into)\s+[$(\\]*{name}(?![A-Za-z0-9_])",
                    after,
                    re.IGNORECASE,
                )
            ):
                placed.add(given.value)
    return placed


def places_a_given(text: str, context: LeakContext) -> bool:
    return bool(_placed(text, context.unplaced))


def _is_given(number: NumberReading, given: Given) -> bool:
    return any(
        written == given.value / factor
        for written, _ in number.readings
        for factor in _factors(number, given.unit)
    )


def _withheld_formulas(
    script: StoredScript, state: PracticeState, visible: Sequence[str]
) -> tuple[tuple[str, ...], tuple[WithheldFormula, ...]]:
    """The names, and the formulas, of the steps still to do that may not be said yet.

    A closed step frees nothing: a later step on the same formula still withholds it.
    """
    undone = [
        (step, own.formula_revealed)
        for position, (step, own) in enumerate(zip(script.steps, state.steps, strict=True))
        if position not in state.done_steps
    ]
    told = {
        name.casefold() for step, revealed in undone if revealed for name in formula_names(step)
    }
    names: list[str] = []
    formulas = []
    for step, revealed in undone:
        if revealed:
            continue
        every = formula_names(step)
        hidden = [
            name
            for name in every
            if name.casefold() not in told and not any(mentions(text, name) for text in visible)
        ]
        names += hidden
        if len(hidden) == len(every):
            formulas.append(WithheldFormula(step.formula.name, step.formula.display))
    return tuple(dict.fromkeys(names)), tuple(formulas)


def check_draft(
    reply: str,
    citations: Sequence[Mapping[str, Any]],
    context: LeakContext,
    stage: int,
    offered_ids: Sequence[str],
) -> list[str]:
    """The violation codes of a draft reply; empty when it may be sent."""
    excerpts = [text for chip in citations for text in chip.get("excerpts") or []]
    headings = [
        str(chip[key])
        for chip in citations
        for key in ("label", "file", "section")
        if chip.get(key)
    ]
    found = {
        "number": any(_states_open_number(text, context) for text in (reply, *excerpts)),
        "symbolic": _states_open_expression(reply, context),
        "token_run": _copies_withheld_text(reply, context),
        "citation": _names_unknown_source(reply, offered_ids),
        "formula": any(names_withheld(text, context) for text in (reply, *excerpts, *headings)),
        "placement": places_a_given(reply, context),
    }
    violations = [code for code, hit in found.items() if hit]
    _LOG.info(
        "apollo_practice_leak_check stage=%s open_checks=%s excerpts=%s violations=%s",
        stage,
        len(context.open_checks),
        len(excerpts),
        violations,
    )
    return violations


def scrub_script_text(text: str, context: LeakContext) -> str | None:
    """``text``, or ``None`` when it states a number of an open step."""
    return None if _states_open_number(text, context) else text


def scrub_for_student(text: str, context: LeakContext) -> str | None:
    """Script text for the writer or the student: also ``None`` when it names a withheld formula."""
    return None if names_withheld(text, context) else scrub_script_text(text, context)


def names_withheld(text: str, context: LeakContext) -> bool:
    return any(mentions(text, name) for name in context.withheld_names)


def states_open_value(text: str, context: LeakContext) -> bool:
    """Whether ``text`` holds a number or an expression that answers an open check."""
    return _states_open_number(text, context) or _states_open_expression(text, context)


@dataclass(frozen=True)
class _Target:
    symbol: re.Pattern[str]  # "v2", "v2 =", "v_2 is" written just before a number
    value: Decimal
    tol: Decimal
    integer: bool
    unit: Unit | None
    weak: bool


def _target(check: StoredNumericCheck) -> _Target:
    return _Target(
        symbol=re.compile(
            rf"(?<![A-Za-z0-9_]){spelled(check.symbol)}\s*(?:is|of|[=≈:,])?\s*$", re.IGNORECASE
        ),
        value=Decimal(check.expected_value),
        tol=Decimal(check.tol_abs),
        integer=check.value_kind == "integer",
        unit=parse_unit(check.unit) if check.unit else None,
        weak=check.leak_check == "weak",
    )


def _states_open_number(text: str, context: LeakContext) -> bool:
    targets = [
        _target(item.check)
        for item in context.open_checks
        if isinstance(item.check, StoredNumericCheck)
    ]
    if not targets:
        return False
    # The number reader stops there, so the rest would pass unread.
    if len(text) > MAX_TEXT_CHARS:
        return True
    scanned = _MARKER.sub(" ", text)
    prepared = prepare(scanned)
    with localcontext(prec=50):
        numbers = (*find_numbers(scanned), *_closed_forms(prepared))
        return any(
            _states(number, target, prepared, context) for number in numbers for target in targets
        )


def _closed_forms(prepared: str) -> list[NumberReading]:
    found = []
    for span in _CLOSED_SPAN.finditer(prepared):
        if not re.search(_CLOSED_MARK, span[0]) or (constant := read_constant(span[0])) is None:
            continue
        value = constant[0]
        # A unit is outside the span; the unit-ignored reading covers it.
        found.append(
            NumberReading(
                readings=((value, Decimal(0)),),
                raw=span[0].strip(),
                start=span.start(),
                end=span.end(),
                exact=True,
                percent=False,
                unit=None,
                unit_text="",
                unit_unknown=False,
            )
        )
    return found


def _factors(number: NumberReading, expected: Unit | None) -> set[Decimal]:
    """Every worth of one written unit in the check's unit, the unit ignored included."""
    factors = {Decimal(1)}
    if written := number.unit:
        if expected is None:
            factors.add(as_decimal(written.scale))
        else:
            if (ratio := conversion_factor(written, expected)) is not None:
                factors.add(as_decimal(ratio))
            if written.dims == NO_DIMS:
                factors |= {
                    as_decimal(written.scale),
                    as_decimal(written.scale / expected.scale),
                }
    # A bare fraction where a percentage is asked.
    if expected is not None and expected.dims == NO_DIMS:
        factors.add(as_decimal(1 / expected.scale))
    return factors


def _states(number: NumberReading, target: _Target, prepared: str, context: LeakContext) -> bool:
    for written, quantum in number.readings:
        if not any(
            _matches(target, written, quantum, factor) for factor in _factors(number, target.unit)
        ):
            continue
        visible = written in context.given or any(
            _rounds(value, written, quantum) for value in context.closed
        )
        if target.weak:
            # The value is visible somewhere already, so only an answer-shaped use counts.
            if _follows_symbol(number, target, prepared):
                return True
            if not visible and _reads_as_result(number, target, prepared):
                return True
        elif not (visible or _is_label(number, prepared)):
            return True
    return False


def _matches(target: _Target, written: Decimal, quantum: Decimal, factor: Decimal) -> bool:
    expected, tol = target.value / factor, target.tol / factor
    if target.integer:
        return written == expected
    return accept(expected, written, quantum, tol) and not is_too_coarse(expected, written, quantum)


def _rounds(value: Decimal, written: Decimal, quantum: Decimal) -> bool:
    return accept(value, written, quantum, Decimal(0)) and not is_too_coarse(
        value, written, quantum
    )


def _before(number: NumberReading, prepared: str) -> str:
    return prepared[: number.start].rstrip(" ($*{\"'")


def _follows_symbol(number: NumberReading, target: _Target, prepared: str) -> bool:
    return target.symbol.search(_before(number, prepared)) is not None


def _reads_as_result(number: NumberReading, target: _Target, prepared: str) -> bool:
    """Beside an equals sign, or written with the step's unit."""
    after = prepared[number.end :].lstrip(" )$*}\"'")
    has_unit = (
        target.unit is not None and number.unit is not None and number.unit.dims == target.unit.dims
    )
    return (
        has_unit or _before(number, prepared).endswith(("=", "≈")) or after.startswith(("=", "≈"))
    )


def _is_label(number: NumberReading, prepared: str) -> bool:
    """A bare single digit naming something: "good 1", or a list marker."""
    if not (len(number.raw) == 1 and number.raw.isdigit()) or number.unit or number.percent:
        return False
    before = prepared[: number.start]
    if _LABEL_BEFORE.search(before):
        return True
    return bool(_LINE_START.search(before) and _LIST_MARK.match(prepared, number.end))


def _expressions(text: str) -> list[str]:
    """Math spans, and what each clause writes after its last "="."""
    found = [
        next(group for group in match.groups() if group) for match in _MATH_SPAN.finditer(text)
    ]
    for clause in _CLAUSE_END.split(text):
        if "=" not in clause:
            continue
        side = clause.rsplit("=", 1)[1]
        cuts = [len(side), *(match.start() for match in _EXPRESSION_END.finditer(side))]
        found += [side[:cut].strip(" $*") for cut in cuts]
    return found


def _states_open_expression(text: str, context: LeakContext) -> bool:
    checks = [
        item.check for item in context.open_checks if isinstance(item.check, StoredSymbolicCheck)
    ]
    if not checks:
        return False
    return any(
        judge_symbolic(expression, check) == "correct"
        for expression in _expressions(text)
        for check in checks
    )


def _runs(text: str) -> set[tuple[str, ...]]:
    tokens = [token.lower() for token in _TOKEN.findall(text)]
    return {tuple(tokens[i : i + TOKEN_RUN]) for i in range(len(tokens) - TOKEN_RUN + 1)}


def _copies_withheld_text(reply: str, context: LeakContext) -> bool:
    withheld: set[tuple[str, ...]] = set()
    for item in context.open_checks:
        check = item.check
        withheld |= _runs(
            check.expected_text if isinstance(check, StoredIdeaCheck) else check.worked_line
        )
    # A worked line starts with the formula itself, which the writer was told to state.
    for visible in (context.writer_text, context.problem_text, context.student_text):
        withheld -= _runs(visible)
    return bool(withheld & _runs(reply))


def _names_unknown_source(reply: str, offered_ids: Sequence[str]) -> bool:
    offered = set(offered_ids)
    return any(
        source_id not in offered
        for reference in SOURCE_REFERENCE.findall(reply)
        for source_id in SOURCE_ID.findall(reference)
    )
