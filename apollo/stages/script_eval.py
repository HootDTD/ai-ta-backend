"""From a model's step-script draft to a stored script, or every reason it is not usable.

Authoring-time only (SymPy, contracts 6.1): no request handler may import this.
Synchronous, with no database and no model call. A failure is ``correctness``
when a number or a function is wrong or cannot be computed, else ``format``.
"""

from __future__ import annotations

import ast
import logging
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from typing import Any, Literal

import sympy

from apollo.stages.diagnostics import build_diagnostics
from apollo.stages.exprread import read_constant
from apollo.stages.numparse import find_numbers
from apollo.stages.residual import check_residuals
from apollo.stages.rounding import accept, format_value, is_too_coarse
from apollo.stages.safe_expr import (
    CheckedExpression,
    ExpressionError,
    check_expression,
    symbol_name_problem,
)
from apollo.stages.script_schema import (
    IdeaCheck,
    NumericCheck,
    ProblemFacts,
    ScriptDraft,
    ScriptInput,
    ScriptStep,
    StoredScript,
    SymbolicCheck,
    derived_names,
)
from apollo.stages.sympy_eval import (
    evaluate,
    exact,
    exact_text,
    rounding_tolerance,
    to_decimal,
    to_number,
    verify_symbolic,
)
from apollo.stages.units import parse_unit
from apollo.stages.worked_line import check_latex_name, render_latex, worked_line

logger = logging.getLogger(__name__)

# A model can write 1e999999999, which SymPy would expand into that many digits.
_MAX_MAGNITUDE = 100
_STANDALONE_NUMBER = re.compile(r"(?<![A-Za-z_\d])\d")
_ROUNDING_CALLS = frozenset({"floor", "ceiling"})

Kind = Literal["format", "correctness"]


@dataclass(frozen=True)
class ScriptFailure:
    kind: Kind
    where: str
    message: str


@dataclass(frozen=True)
class ScriptEvaluation:
    stored: StoredScript | None
    failures: tuple[ScriptFailure, ...]

    @property
    def usable(self) -> bool:
        return self.stored is not None and not self.failures


def evaluate_script(
    draft: ScriptDraft, facts: ProblemFacts, *, material_doc_ids: Collection[int] = ()
) -> ScriptEvaluation:
    """Check ``draft`` against the problem and fill every field code owns.

    All failures are collected, because one repair call has to fix them all.
    ``material_doc_ids`` are the documents whose excerpts the writer was given.
    """
    evaluation = _Evaluator(draft, facts, frozenset(material_doc_ids)).run()
    logger.info(
        "script evaluated usable=%s failures=%s",
        evaluation.usable,
        [f"{failure.kind}:{failure.where}" for failure in evaluation.failures],
    )
    return evaluation


@dataclass
class _Scope:
    """What an expression of one step may name. A ``None`` value did not resolve."""

    values: dict[str, sympy.Expr | None]
    latex: dict[str, str]
    units: dict[str, str | None]
    used: set[str]
    # Cleared by an expression that cannot be read: what it uses is then unknown.
    all_read: bool = True


class _Evaluator:
    def __init__(
        self, draft: ScriptDraft, facts: ProblemFacts, material_doc_ids: frozenset[int]
    ) -> None:
        self.draft = draft
        self.facts = facts
        self.material_doc_ids = material_doc_ids
        self.problem_names = _problem_names(facts)
        self.failures: list[ScriptFailure] = []
        self.constants: dict[str, Decimal | None] = {}
        self.produced: set[str] = set()
        self.results: dict[str, sympy.Expr] = {}
        # Results that could not be computed; what needs them is skipped silently.
        self.broken: set[str] = set()
        self.material: dict[str, sympy.Expr] = {}
        self.rounded_integers: set[str] = set()
        # Names and units already reported, so printing does not report them again.
        self.unprintable: set[str] = set()

    def fail(self, where: str, message: str, kind: Kind = "format") -> None:
        self.failures.append(ScriptFailure(kind, where, message))

    def run(self) -> ScriptEvaluation:
        self._constants()
        self._unit("answer", self.draft.answer.unit)
        steps = [self._step(number, step) for number, step in enumerate(self.draft.steps, 1)]
        kind = self._answer()
        self._coverage()
        residual = self._residuals()
        if self.failures:
            return ScriptEvaluation(None, tuple(self.failures))
        stored = StoredScript.model_validate(
            self.draft.model_dump(exclude={"steps"})
            | {"kind": kind, "checks_summary": {"residual": residual}, "steps": steps}
        )
        return ScriptEvaluation(stored, ())

    def _constants(self) -> None:
        for constant in self.draft.constants:
            symbol, where = constant.symbol, f"constant {constant.symbol}"
            self._name(where, symbol)
            self._latex(where, symbol, constant.latex)
            self._unit(where, constant.unit)
            if symbol in self.facts.given_values or symbol in self.constants:
                self.fail(where, f"{symbol!r} already has a value")
                continue
            self.constants[symbol] = _read_decimal(constant.value)
            if self.constants[symbol] is None:
                self.fail(where, f"value {constant.value!r} is not a number")

    def _name(self, where: str, name: str) -> None:
        if problem := symbol_name_problem(name, problem_names=self.problem_names):
            self.fail(where, f"symbol {name!r} is {problem}")

    def _latex(self, where: str, symbol: str, latex: str) -> None:
        if problem := check_latex_name(latex):
            self.unprintable.add(symbol)
            self.fail(where, f"LaTeX name {latex!r}: {problem}")

    def _unit(self, where: str, unit: str | None) -> bool:
        if unit is None or parse_unit(unit) is not None:
            return True
        self.fail(where, f"unit {unit!r} is not in the units table")
        return False

    def _step(self, number: int, step: ScriptStep) -> dict[str, Any]:
        where = f"step {number}"
        ids = {str(item.get("id")) for item in self.facts.steps}
        for unknown in [covered for covered in step.covers if covered not in ids]:
            self.fail(where, f"covers {unknown!r}, which is not a reference solution step")
        self._text_rules(where, step)

        own = {check.symbol for check in step.checks if not isinstance(check, IdeaCheck)}
        scope = _Scope({}, {}, {}, set())
        inputs = [self._input(where, item, own, scope) for item in step.inputs]
        declared = set(scope.values)

        checks: list[dict[str, Any] | None] = []
        display: list[str] = []
        for index, check in enumerate(step.checks):
            if isinstance(check, IdeaCheck):
                if not check.expected_text.strip() or not all(p.text.strip() for p in check.accept):
                    self.fail(where, "an idea check has an empty expected_text or accept part")
                checks.append(check.model_dump())
                continue
            label = f"{where} check {check.symbol}"
            self._new_symbol(label, check.symbol)
            self._latex(label, check.symbol, check.latex)
            if isinstance(check, NumericCheck):
                checks.append(self._numeric(label, step, index, check, scope, display))
            else:
                checks.append(self._symbolic(label, check, scope))
            self.produced.add(check.symbol)

        if own and scope.all_read and (unused := sorted(declared - scope.used)):
            self.fail(where, f"inputs {unused} are not used by any check of the step")
        return step.model_dump() | {
            "formula": step.formula.model_dump() | {"display": r",\quad ".join(display)},
            "inputs": inputs,
            "checks": checks,
        }

    def _text_rules(self, where: str, step: ScriptStep) -> None:
        phrases = [p for p in (step.formula.name, *step.formula.aliases) if p.strip()]
        shown = {
            "name": step.name,
            "instruction": step.instruction,
            "why": step.why,
            "usual_mistake": step.usual_mistake,
            "hints.nudge": step.hints.nudge,
        }
        for field, text in shown.items():
            if named := [p for p in phrases if _mentions(text, p)]:
                self.fail(where, f"{field} names the formula ({named[0]!r})")
        if _STANDALONE_NUMBER.search(step.name):
            self.fail(where, f"name {step.name!r} holds a number")

    def _input(self, where: str, item: ScriptInput, own: set[str], scope: _Scope) -> dict[str, Any]:
        symbol, label = item.symbol, f"{where} input {item.symbol}"
        self._name(label, symbol)
        self._latex(label, symbol, item.latex)
        self._unit(label, item.unit)
        value: sympy.Expr | None = None
        if symbol in scope.values:
            self.fail(label, f"{symbol!r} is listed twice")
        elif symbol in own:
            self.fail(label, f"a step must not list its own result {symbol!r} as an input")
        else:
            value = self._resolve(label, item)
            scope.values[symbol] = value
            scope.latex[symbol] = item.latex
            scope.units[symbol] = item.unit
        return item.model_dump() | {
            # A material value is kept as written: its figures are all code knows of it.
            "value": None if value is None else _value_text(item, value),
            "verified": item.source.kind != "material",
        }

    def _resolve(self, where: str, item: ScriptInput) -> sympy.Expr | None:
        """The input's value from the source code trusts, or ``None`` with a reason."""
        symbol, source = item.symbol, item.source
        if source.kind == "given":
            if symbol in self.facts.given_values:
                return exact(self.facts.given_values[symbol])
            self.fail(where, f"the problem has no such given: {symbol!r}")
        elif source.kind == "constant":
            if symbol in self.constants:
                number = self.constants[symbol]
                return None if number is None else exact(number)
            self.fail(where, f"there is no constant {symbol!r}")
        elif source.kind == "step":
            if symbol in self.results:
                return self.results[symbol]
            if symbol not in self.broken:
                self.fail(where, f"no earlier numeric check produces {symbol!r}")
        else:
            number = _read_decimal(item.value or "")
            if source.doc_id not in self.material_doc_ids:
                self.fail(where, f"material {symbol!r} needs a doc_id of a retrieved document")
            elif not source.note.strip():
                self.fail(where, f"material {symbol!r} needs a note saying where it is read")
            elif number is None:
                self.fail(where, f"material {symbol!r} value {item.value!r} is not a number")
            else:
                self.material[symbol] = exact(number)
                return self.material[symbol]
        return None

    def _new_symbol(self, where: str, symbol: str) -> None:
        self._name(where, symbol)
        if symbol in self.facts.given_values or symbol in self.constants or symbol in self.produced:
            self.fail(where, f"{symbol!r} already has a value: each symbol is produced once")

    def _read_expression(
        self,
        where: str,
        source: str,
        names: Collection[str],
        scope: _Scope,
        bound: Collection[str] = (),
    ) -> CheckedExpression | None:
        try:
            checked = check_expression(source, names=names, bound=bound)
        except ExpressionError as error:
            scope.all_read = False
            self.fail(where, f"expression {source!r}: {error}")
            return None
        scope.used |= checked.names
        return checked

    def _is_bare_answer(self, where: str, symbol: str, checked: CheckedExpression) -> bool:
        if symbol != self.draft.answer.symbol or not checked.is_literal_only:
            return False
        self.fail(where, f"{checked.source!r}: write the calculation, not its result")
        return True

    def _numeric(
        self,
        where: str,
        step: ScriptStep,
        index: int,
        check: NumericCheck,
        scope: _Scope,
        display: list[str],
    ) -> dict[str, Any] | None:
        symbol = check.symbol
        printable_unit = self._unit(where, check.unit)
        for name in check.bound:
            self._name(where, name)
        checked = self._read_expression(
            where, check.expression, scope.values.keys(), scope, check.bound
        )
        value: sympy.Expr | None = None
        tolerance = Decimal(0)
        if checked is not None and not self._is_bare_answer(where, symbol, checked):
            values = {n: v for n in checked.names if (v := scope.values[n]) is not None}
            if values.keys() == checked.names:
                try:
                    value = evaluate(checked, values)
                    # SymPy's PrecisionExhausted: floor(exp(1000)) has no digits to give.
                    expected = to_decimal(value)
                    tolerance = rounding_tolerance(checked, values, derived_names(step, index))
                except (ExpressionError, ArithmeticError) as error:
                    value = None
                    self.fail(where, f"expression {check.expression!r}: {error}", "correctness")
        earlier = {name: to_decimal(result) for name, result in self.results.items()}
        scope.values[symbol] = value
        scope.latex[symbol] = check.latex
        scope.units[symbol] = check.unit
        if checked is None or value is None:
            self.broken.add(symbol)
            return None
        self.results[symbol] = value
        if _calls(checked) & _ROUNDING_CALLS and check.value_kind == "integer":
            self.rounded_integers.add(symbol)

        if check.value_kind == "integer" and expected != expected.to_integral_value():
            self.fail(where, f"an integer check comes to {format_value(expected)}")
        else:
            self._claim(where, check, expected, tolerance)

        if not printable_unit or self.unprintable & (checked.names | {symbol}):
            return None
        numbers = {n: to_number(v) for n, v in scope.values.items() if v is not None}
        try:
            line = worked_line(
                checked,
                symbol_latex=check.latex,
                latex_names=scope.latex,
                values=numbers,
                value_text=format_value(expected),
                unit=check.unit,
            )
            display.append(f"{check.latex} = {render_latex(checked, scope.latex)}")
        except ExpressionError as error:
            self.fail(where, str(error))
            return None
        diagnostics = build_diagnostics(
            checked,
            expected=expected,
            unit=check.unit,
            inputs=numbers,
            input_units=scope.units,
            derived_names=derived_names(step, index),
            earlier_values=earlier,
        )
        return check.model_dump() | {
            "expected_value": str(expected),
            "expected_exact": exact_text(value),
            "tol_abs": str(tolerance),
            "worked_line": line,
            "diagnostics": diagnostics,
            "leak_check": self._leak_check(to_number(value), checked, numbers, symbol),
        }

    def _claim(self, where: str, check: NumericCheck, expected: Decimal, tol: Decimal) -> None:
        """The writer's own result is judged by the rule students are judged by."""
        claimed = check.claimed_value
        if constant := read_constant(claimed):
            readings: tuple[tuple[Decimal, Decimal], ...] = ((constant[0], Decimal(0)),)
        elif len(numbers := find_numbers(claimed)) == 1:
            readings = numbers[0].readings
        else:
            self.fail(where, f"claimed_value {claimed!r} must be one number")
            return
        integer = check.value_kind == "integer"
        if not any(
            written == expected
            if integer
            else accept(expected, written, quantum, tol)
            and not is_too_coarse(expected, written, quantum)
            for written, quantum in readings
        ):
            self.fail(
                where,
                f"claimed_value {claimed} of {check.symbol} disagrees with the expression, "
                f"which gives {format_value(expected)}",
                "correctness",
            )

    def _leak_check(
        self,
        expected: Fraction | Decimal,
        checked: CheckedExpression,
        numbers: Mapping[str, Fraction | Decimal],
        symbol: str,
    ) -> Literal["strict", "weak"]:
        """``weak`` when the student can already see the number, so a scan means nothing."""
        seen: list[Fraction | Decimal] = [v for name, v in numbers.items() if name != symbol]
        seen += checked.literals
        seen += [v for n in find_numbers(self.facts.problem_text) for v, _ in n.readings]
        return "weak" if expected in seen else "strict"

    def _symbolic(self, where: str, check: SymbolicCheck, scope: _Scope) -> dict[str, Any] | None:
        variable = check.variable
        self._name(where, variable)
        if variable in scope.values or variable in self.facts.given_values:
            scope.all_read = False
            self.fail(where, f"variable {variable!r} already has a value")
            return None
        names = scope.values.keys() | {variable}
        checked = self._read_expression(where, check.expression, names, scope)
        of = self._read_expression(where, check.verify.of, names, scope)
        if checked is None or of is None or self._is_bare_answer(where, check.symbol, checked):
            return None
        needed = (checked.names | of.names) - {variable}
        values = {n: v for n in needed if (v := scope.values[n]) is not None}
        if values.keys() != needed:
            return None
        low, high = check.domain
        try:
            samples = verify_symbolic(
                checked,
                of,
                kind=check.verify.kind,
                variable=variable,
                values=values,
                domain=(low, high),
            )
        except ExpressionError as error:
            self.fail(where, str(error), "correctness")
            return None
        if self.unprintable & (checked.names | {check.symbol}):
            return None
        try:
            line = render_latex(checked, {**scope.latex, variable: variable})
        except ExpressionError as error:
            self.fail(where, str(error))
            return None
        return check.model_dump() | {
            "samples": [{"x": str(x), "value": str(value)} for x, value in samples],
            "worked_line": f"{check.latex} = {line}",
        }

    def _answer(self) -> Literal["numeric", "symbolic", "conceptual"]:
        """Hold the script to the problem's target and say what kind it is."""
        symbol, target = self.draft.answer.symbol, self.facts.target_unknown
        results = [
            check
            for step in self.draft.steps
            for check in step.checks
            if not isinstance(check, IdeaCheck)
        ]
        if target.isidentifier() and symbol != target:
            self.fail("script", f"answer.symbol must be the problem's target {target!r}")
        elif symbol is not None and (not results or results[-1].symbol != symbol):
            self.fail("script", f"the answer {symbol!r} must be produced by the last check")
        for check in results:
            if check.symbol == symbol:
                return "numeric" if isinstance(check, NumericCheck) else "symbolic"
        return "conceptual"

    def _coverage(self) -> None:
        covered = {covered for step in self.draft.steps for covered in step.covers}
        missing = [
            str(item.get("id"))
            for item in self.facts.steps
            if item.get("entry_type") == "procedure_step" and str(item.get("id")) not in covered
        ]
        if missing:
            self.fail("script", f"no step covers {', '.join(missing)}")

    def _residuals(self) -> dict[str, int]:
        constants = {n: exact(v) for n, v in self.constants.items() if v is not None}
        givens = {n: exact(v) for n, v in self.facts.given_values.items()}
        report = check_residuals(
            self.facts,
            {**self.material, **self.results, **constants, **givens},
            rounded_integer_symbols=self.rounded_integers,
        )
        for step_id, left_over in report.mismatches:
            self.fail(
                f"reference step {step_id}",
                f"the values do not satisfy it: {left_over}",
                "correctness",
            )
        return {"checked": report.checked, "not_checkable": report.not_checkable}


def _problem_names(facts: ProblemFacts) -> frozenset[str]:
    """The identifiers the problem itself uses; only these may claim I, E, Q and the like."""
    equations = " ".join(
        str((step.get("content") or {}).get("symbolic") or "") for step in facts.steps
    )
    return frozenset(
        {*facts.given_values, facts.target_unknown, *re.findall(r"[A-Za-z_]\w*", equations)}
    )


def _read_decimal(text: str) -> Decimal | None:
    try:
        number = Decimal(text.strip())
    except InvalidOperation:
        return None
    if not number.is_finite() or abs(number.adjusted()) > _MAX_MAGNITUDE:
        return None
    return number


def _value_text(item: ScriptInput, value: sympy.Expr) -> str:
    if item.source.kind == "material" and item.value is not None:
        return item.value.strip()
    return str(to_decimal(value))


def _mentions(text: str, phrase: str) -> bool:
    """Whether ``phrase`` appears in ``text`` as whole words, in any case."""
    haystack, needle = (" ".join(part.casefold().split()) for part in (text, phrase))
    return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None


def _calls(checked: CheckedExpression) -> set[str]:
    return {
        node.func.id
        for node in ast.walk(checked.tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
