"""Stage 3, Coached: a plan, the student's own order, three hints (contracts 6.5).

Pure, like ``engine``. No step is in play, so ``state.current`` stays null and a
message is read against every undone step. The judge numbers their unmet checks
in one flat list (``open_checks``); each step is then read and marked with the
engine's own functions. A result counts only where something ties it to its
check, so a right number is never a miss and a repeated given closes nothing.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import NamedTuple

from apollo.stages.model import COACHED
from apollo.stages.numeric_verdict import NumericVerdict, judge_numeric
from apollo.stages.numparse import find_numbers, prepare
from apollo.stages.practice.engine import (
    _HALF_READ,
    _UNSETTLED,
    Action,
    Ask,
    CheckVerdict,
    HintLevel,
    JudgeResult,
    Offer,
    Readings,
    Transition,
    TransitionKind,
    _closed,
    _is_miss,
    _keep_wrong,
    _mark_step,
    _Marks,
    _names,
    _student_values,
    _with_hint,
    _written,
    read_message,
)
from apollo.stages.practice.formula_names import safe_step_names
from apollo.stages.practice.state import (
    HINT_LIMIT,
    Plan,
    PracticeState,
    build_summary,
)
from apollo.stages.script_schema import (
    StoredCheck,
    StoredIdeaCheck,
    StoredNumericCheck,
    StoredScript,
    evaluation_inputs,
)
from apollo.stages.units import conversion_factor, parse_unit

_DECLINED = ("question", "off_topic", "hint_request")
# Verdicts on a check that did not count which Hoot may still speak to.
_SAYABLE = ("ask_again", "unmet", "partly", "unclear")


class OpenCheck(NamedTuple):
    step: int
    check_index: int  # among the step's checks
    check: StoredCheck


@dataclass(frozen=True)
class _StepRead:
    """What this message did to one undone step."""

    marks: _Marks
    credited: frozenset[int]  # check indexes satisfied by this message
    touched: frozenset[int]  # check indexes the message gave something for
    worked: bool  # it states a value or expression of the step, or what counted


def open_checks(state: PracticeState, script: StoredScript) -> tuple[OpenCheck, ...]:
    """Unmet checks of undone steps. A position here is the judge's flat check number."""
    return tuple(
        OpenCheck(position, index, check)
        for position, step in enumerate(script.steps)
        if position not in state.done_steps
        for index, check in enumerate(step.checks)
        if index not in state.steps[position].met
    )


def read_coached(state: PracticeState, script: StoredScript, message: str) -> Readings:
    """The ordinary reading of every undone step, each as if it were in play."""
    by_step = {}
    for position in range(len(script.steps)):
        if position in state.done_steps:
            continue
        reading = read_message(state.model_copy(update={"current": position}), script, message)
        by_step[position] = replace(reading, early={})  # each step has its own reading
    prepared = prepare(message)
    return Readings(
        numeric={},
        symbolic={},
        early={},
        by_step=by_step,
        named_symbols=frozenset(
            symbol
            for item in open_checks(state, script)
            if not isinstance(item.check, StoredIdeaCheck)
            and _names(prepared, symbol := item.check.symbol)
        ),
        has_number=bool(find_numbers(message)),
    )


def next_hint(state: PracticeState) -> tuple[int, HintLevel] | None:
    """(the step, the level) the hint control would give, or ``None``."""
    if state.hints_used >= HINT_LIMIT:
        return None
    for position, step in enumerate(state.steps):
        if position not in state.done_steps and not step.needs_reason:
            if step.formula_revealed:
                return None
            return position, "formula" if step.nudged else "step"
    return None


def decide_coached(
    state: PracticeState,
    script: StoredScript,
    action: Action,
    readings: Readings | None,
    judge: JudgeResult | None,
) -> Transition:
    if action == "open":
        update = {"current": None, "step_names": safe_step_names(script)}
        return Transition(state=state.model_copy(update=update), stage=COACHED, kind="open")
    if action == "hint":
        return _hint(state)
    if action == "answer" and readings is not None and judge is not None:
        return _answer(state, script, readings, judge)
    raise ValueError(f"stage {COACHED} has no transition for {action!r}")


def _hint(state: PracticeState) -> Transition:
    turns = state.turns + 1
    hint = next_hint(state)
    if hint is None:
        return Transition(
            state=state.model_copy(update={"turns": turns}),
            stage=COACHED,
            kind="hint_offer",
            offer="more_help",
        )
    position, level = hint
    steps = list(state.steps)
    steps[position] = _with_hint(steps[position], level)
    used = state.hints_used + 1
    return Transition(
        state=state.model_copy(update={"steps": steps, "hints_used": used, "turns": turns}),
        stage=COACHED,
        kind="hint",
        hint_given=level,
        hint_step=position,
        offer="more_help" if used >= HINT_LIMIT else None,
    )


def _offer(state: PracticeState) -> Offer:
    return "hint" if next_hint(state) else "more_help"


def _for_step(judge: JudgeResult, checks: Sequence[OpenCheck], position: int) -> JudgeResult:
    """The flat judge result as one step's."""
    local = {
        number: item.check_index for number, item in enumerate(checks) if item.step == position
    }
    idea = [i.model_copy(update={"check": local[i.check]}) for i in judge.idea if i.check in local]
    stated = [
        s.model_copy(update={"check": local[s.check]}) for s in judge.stated if s.check in local
    ]
    return judge.model_copy(update={"idea": idea, "stated": stated})


def _in_unit_of(reading: NumericVerdict | None, check: StoredNumericCheck) -> bool:
    """Whether code read a number written in a unit of the check's kind."""
    if reading is None or not reading.unit or not check.unit:
        return False
    given, wanted = parse_unit(reading.unit), parse_unit(check.unit)
    return given is not None and wanted is not None and conversion_factor(given, wanted) is not None


def _read_step(
    state: PracticeState,
    script: StoredScript,
    position: int,
    readings: Readings,
    judge: JudgeResult,
    *,
    plan_turn: bool,
) -> _StepRead:
    own_judge = _for_step(judge, open_checks(state, script), position)
    in_play = state.model_copy(update={"current": position})
    checks = script.steps[position].checks
    marks = _mark_step(in_play, script, readings.by_step[position], own_judge)
    # A check the judge named, by a transcription or by an idea it accepted.
    named = {item.check for item in own_judge.stated}
    named |= {item.check for item in own_judge.idea if item.verdict == "right"}

    def tied(index: int) -> bool:
        check = checks[index]
        if isinstance(check, StoredIdeaCheck) or index in named:
            return True
        if judge.matched_step == position or check.symbol in readings.named_symbols:
            return True
        weak = isinstance(check, StoredNumericCheck) and check.leak_check == "weak"
        return check.symbol == script.answer.symbol and not weak

    # A plan sentence explains no step, so it closes no idea check.
    credited = frozenset(
        i
        for i in marks.met
        if tied(i) and not (plan_turn and isinstance(checks[i], StoredIdeaCheck))
    )
    # An unverified transcription has no number left and says "unclear".
    touched = {item.check for item in own_judge.stated if item.number or item.verdict != "unclear"}
    touched |= {i for i, v in readings.by_step[position].symbolic.items() if v != "unreadable"}
    touched |= {
        index
        for index, check in enumerate(checks)
        if not isinstance(check, StoredIdeaCheck)
        # A value held against the step on the judge's own number is one it gave.
        and (check.symbol in readings.named_symbols or check.symbol in marks.wrong_numbers)
    }
    worked = bool(credited or touched)
    # A number in a check's unit may only repeat a given: it can be asked about,
    # but it does not work the step.
    numbers = readings.by_step[position].numeric
    touched |= {
        index
        for index, check in enumerate(checks)
        if isinstance(check, StoredNumericCheck) and _in_unit_of(numbers.get(index), check)
    }
    # The judge answers for symbolic checks on any message, so only idea checks count.
    touched |= {i.check for i in own_judge.idea if isinstance(checks[i.check], StoredIdeaCheck)}
    return _StepRead(marks, credited, credited | touched, worked)


def _answers(state: PracticeState, script: StoredScript, written: str) -> set[tuple[int, int]]:
    """The open numeric checks ``written`` is a right answer to."""
    found = set()
    values = _student_values(state)
    for item in open_checks(state, script):
        if not isinstance(item.check, StoredNumericCheck):
            continue
        verdict = judge_numeric(
            written,
            item.check,
            inputs=evaluation_inputs(script.steps[item.step], item.check_index),
            reported=values,
        )
        if verdict.is_accepted or verdict.outcome == "too_coarse":
            found.add((item.step, item.check_index))
    return found


def _accepted_texts(state: PracticeState, script: StoredScript) -> set[str]:
    """What the student wrote for every numeric check already satisfied."""
    return {
        own.reported[check.symbol].text
        for step, own in zip(script.steps, state.steps, strict=True)
        for index, check in enumerate(step.checks)
        if index in own.met and isinstance(check, StoredNumericCheck)
    }


@dataclass(frozen=True)
class _Charge:
    """What may be held against the one step the message is about."""

    marks: _Marks  # only the errors that can cost a try
    elsewhere: bool  # a number there answers another open check, and is not tied to it
    unbacked: tuple[int, ...]  # other checks the engine would have charged


def _charge(
    state: PracticeState,
    script: StoredScript,
    reads: dict[int, _StepRead],
    readings: Readings,
    target: int,
    matched: bool,
) -> _Charge:
    """``engine.numeric_cell`` says whether a number may cost a try. Here the step is
    only the judge's guess, so the number must also answer no other check."""
    marks = reads[target].marks
    credited = {(p, i) for p, r in reads.items() for i in r.credited}
    used = _accepted_texts(state, script)
    charged = {}
    unbacked = []
    elsewhere = False
    for index, judged in marks.numbers.items():
        reading = judged.reading
        check = script.steps[target].checks[index]
        assert isinstance(check, StoredNumericCheck)
        if reading is None or not (reading.is_miss or reading.outcome == "early"):
            continue
        held = check.symbol in marks.wrong_numbers
        written = _written(reading)
        if written not in used and (others := _answers(state, script, written)):
            elsewhere = elsewhere or not others & credited
        elif held and matched and written not in used:
            charged[check.symbol] = reading
        elif held:
            unbacked.append(index)
    symbolic = any(v == "correct" for r in readings.by_step.values() for v in r.symbolic.values())
    marks = replace(
        marks,
        wrong_numbers=charged,
        wrong_symbolic=marks.wrong_symbolic and matched and not symbolic,
        cells=[
            replace(made, cell="reask")
            if made.cell == "charge"
            and getattr(script.steps[target].checks[made.check], "symbol", None) not in charged
            else made
            for made in marks.cells
        ],
    )
    return _Charge(marks, elsewhere, tuple(unbacked))


def _shown_verdicts(
    script: StoredScript, position: int, read: _StepRead, charge: _Charge | None
) -> tuple[CheckVerdict, ...]:
    """What Hoot may say: what counted, and on the matched step what is off or half read."""

    def shown(verdict: CheckVerdict) -> bool:
        if verdict.check in read.credited:
            return True
        if charge is None or verdict.check not in read.touched:
            return False
        check = script.steps[position].checks[verdict.check]
        if verdict.outcome == "wrong" and not isinstance(check, StoredNumericCheck):
            return charge.marks.wrong_symbolic
        if verdict.outcome in ("wrong", "wrong_unit"):
            assert isinstance(check, StoredNumericCheck)
            return check.symbol in charge.marks.wrong_numbers
        return verdict.outcome in _HALF_READ or verdict.outcome in _SAYABLE

    return tuple(v for v in read.marks.verdicts if shown(v))


def _asks(read: _StepRead, charge: _Charge) -> tuple[Ask, ...]:
    """Hoot asks about what was offered; a part not mentioned would say what to do next."""
    open_asks = [
        ask
        for ask in charge.marks.asks
        if ask.what in _UNSETTLED or ask.what == "more" or not read.credited
    ]
    asks = [ask for ask in open_asks if ask.check in read.touched]
    asks += [Ask("confirm", index) for index in charge.unbacked]
    if not asks and open_asks and not read.touched:  # ask, naming nothing
        kinds = {ask.what for ask in open_asks}
        if kinds in ({"explanation"}, {"plain_form"}):
            asks = [Ask(kinds.pop(), None)]
        else:
            asks = [Ask("confirm" if "confirm" in kinds else "value", None)]
    return tuple(asks)


def _answer(
    state: PracticeState, script: StoredScript, readings: Readings, judge: JudgeResult
) -> Transition:
    kind = judge.kind
    turns = state.turns + 1
    plan = state.plan
    verdict = judge.plan_verdict
    # Until a step is done, a plan that did not reach the answer may be restated.
    restating = plan.stated and not plan.accepted and not state.done_steps
    planning = not plan.stated or (restating and verdict in ("reaches", "fails"))
    said = verdict if planning else None
    plan_turn = said in ("reaches", "fails")
    reads = {
        p: _read_step(state, script, p, readings, judge, plan_turn=plan_turn)
        for p in readings.by_step
    }
    reasoned = {reason.step for reason in judge.reasons}

    steps = list(state.steps)
    closing = []
    for position, read in reads.items():
        own = steps[position]
        checks = script.steps[position].checks
        met = set(own.met) | read.credited
        # A reason counts from a message that works the step, or that answers Hoot's
        # "why"; an accepted idea check is one too.
        explained = position in reasoned and (own.needs_reason or (read.worked and not plan_turn))
        reason_ok = (
            own.reason_ok
            or explained
            or any(isinstance(checks[i], StoredIdeaCheck) for i in read.credited)
        )
        steps[position] = own.model_copy(update={"reason_ok": reason_ok})
        if len(met) == len(checks) and reason_ok:
            closing.append(position)
    progress = bool(closing) or any(read.credited for read in reads.values())
    same = state.model_copy(update={"steps": steps, "turns": turns})

    declined = kind in _DECLINED
    if declined and not progress:
        if kind == "hint_request":
            return Transition(state=same, stage=COACHED, kind="hint_offer", offer=_offer(same))
        return Transition(
            state=same, stage=COACHED, kind="question" if kind == "question" else "decline"
        )

    quote = judge.plan_failing_quote if said == "fails" else None
    matched = judge.matched_step if judge.matched_step in reads else None
    if planning and not progress:
        # No try before a plan, but what would cost one after it is said to be wrong.
        wrong = False
        if matched is not None:
            marks = _charge(state, script, reads, readings, matched, True).marks
            wrong = bool(marks.wrong_numbers) or (marks.wrong_symbolic and not marks.met)
        if kind == "give_up":
            return Transition(
                state=same,
                stage=COACHED,
                kind="hint_offer",
                offer=_offer(same),
                wrong_value=wrong,
            )
        new_plan = Plan(
            stated=plan.stated or said in ("reaches", "fails"), accepted=said == "reaches"
        )
        # ``state.steps``: a plan turn, unclear included, keeps no reason.
        return Transition(
            state=state.model_copy(update={"plan": new_plan, "turns": turns}),
            stage=COACHED,
            kind="plan",
            plan=said or "unclear",
            plan_failing_quote=quote,
            wrong_value=wrong,
        )

    target = matched
    if target is None and kind == "give_up":
        target = next(iter(reads))
    charge = None
    miss = False
    if target is not None:
        charge = _charge(state, script, reads, readings, target, matched is not None)
        right_elsewhere = charge.elsewhere and not charge.marks.wrong_numbers
        miss = not (declined or right_elsewhere) and _is_miss(kind, charge.marks, progress=progress)

    for position, read in reads.items():
        own = steps[position]
        reported = dict(own.reported)
        for index in read.credited:
            check = script.steps[position].checks[index]
            if isinstance(check, StoredNumericCheck):
                reported[check.symbol] = read.marks.reported[check.symbol]
        steps[position] = own.model_copy(
            update={"met": sorted(set(own.met) | read.credited), "reported": reported}
        )

    say_mistake = None
    offer: Offer | None = None
    if miss:
        assert target is not None and charge is not None
        own = steps[target]
        reported = dict(own.reported)
        _keep_wrong(reported, charge.marks.wrong_numbers)
        say_mistake = None if own.mistake_said else target
        steps[target] = own.model_copy(
            update={"misses": own.misses + 1, "reported": reported, "mistake_said": True}
        )

    done = list(state.done_steps)
    for position in closing:
        steps[position] = _closed(steps[position])
        done.append(position)
    final = any(
        not isinstance(check, StoredIdeaCheck) and check.symbol == script.answer.symbol
        for position in done
        for check in script.steps[position].checks
    )
    closed = list(closing)
    if final:
        for position in range(len(steps)):
            if position not in done:
                steps[position] = _closed(steps[position], own_route=not steps[position].hints)
                done.append(position)
                closed.append(position)

    owing = []
    for position, read in reads.items():
        if position in done:
            continue
        needs_reason = len(steps[position].met) == len(script.steps[position].checks)
        steps[position] = steps[position].model_copy(update={"needs_reason": needs_reason})
        if needs_reason and (read.credited or position == matched):
            owing.append(position)

    completes = len(done) == len(steps)
    new_state = state.model_copy(
        update={
            "done_steps": done,
            "steps": steps,
            "turns": turns,
            "plan": Plan(stated=True, accepted=plan.accepted or said == "reaches"),
        }
    )
    new_state = new_state.model_copy(update={"summary": build_summary(new_state)})

    if miss:
        focus = target
    elif owing:
        focus = matched if matched in owing else owing[0]
    elif matched is not None:
        focus = matched
    else:
        focus = closed[0] if closed else None

    outcome_kind: TransitionKind = "feedback"
    verdicts: tuple[CheckVerdict, ...] = ()
    asks: tuple[Ask, ...] = ()
    gave_up = miss and kind == "give_up"
    if gave_up or (miss and target is not None and steps[target].misses > 1):
        offer = _offer(new_state)
    if charge is not None and charge.elsewhere and not miss and not progress:
        focus, asks = None, (Ask("which_step", 0),)
    else:
        if focus is not None:
            about_it = charge if focus == matched and not declined else None
            verdicts = _shown_verdicts(script, focus, reads[focus], about_it)
        if focus in owing and not miss:
            asks = (Ask("reason", len(script.steps[focus].checks) - 1),)
        elif charge and focus is not None and focus == matched and focus not in done:
            asks = () if declined or gave_up else _asks(reads[focus], charge)
        elif matched is None and not (progress or miss):
            if judge.matched_step in state.done_steps:
                outcome_kind = "question"
            elif not judge.verifiable:
                outcome_kind = "unverifiable"
            elif readings.has_number:
                asks = (Ask("which_step", 0),)

    held = charge.marks if charge else reads[focus].marks if focus is not None else None
    return Transition(
        state=new_state,
        stage=COACHED,
        kind="ask" if asks and not miss else outcome_kind,
        miss=miss,
        verdicts=verdicts,
        asks=asks,
        cells=tuple(held.cells) if held else (),
        closed_steps=tuple(closed),
        say_mistake=say_mistake,
        completes=completes,
        offer=offer,
        # Work that counted started the attempt: an unclear plan is not asked about again.
        plan=None if said == "unclear" else said,
        plan_failing_quote=quote,
        step=focus,
    )
