"""Do a script's values satisfy the problem's stored reference equations?

Authoring-time only (SymPy). No system is solved: the values are substituted and
what is left of each equation must vanish. A stored equation can be
model-written, so it passes the ``safe_expr`` allowlist before it is parsed, and
is parsed in a child process with a deadline.
"""

from __future__ import annotations

import logging
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

import sympy

from apollo.solver.sympy_exec import parse_zero_form
from apollo.stages.safe_expr import ExpressionError, check_equation, guard_equation_exponents
from apollo.stages.script_schema import ProblemFacts
from apollo.stages.sympy_eval import in_child, is_finite_real, to_decimal, to_number

logger = logging.getLogger(__name__)

_DEADLINE_S = 5.0
# Relative to the largest term: an absolute floor would hide errors in small quantities.
_TOLERANCE = Decimal("1e-6")


@dataclass(frozen=True)
class ResidualReport:
    checked: int
    not_checkable: int
    mismatches: tuple[tuple[str, str], ...]


def check_residuals(
    facts: ProblemFacts,
    values: Mapping[str, sympy.Expr],
    *,
    rounded_integer_symbols: Collection[str] = (),
) -> ResidualReport:
    """Substitute ``values`` into every reference equation that is not display-only.

    ``mismatches`` pairs a step id with what was left over. An equation that
    cannot be parsed, or keeps a symbol without a value, is neither pass nor
    fail; so is one holding an integer that was rounded up from a bound.
    """
    aliases = _aliases(facts.steps)
    known = _with_aliases(values, aliases)
    checked = not_checkable = 0
    mismatches: list[tuple[str, str]] = []
    for step in facts.steps:
        content = step.get("content") or {}
        if step.get("entry_type") != "equation" or content.get("display") is True:
            continue
        step_id = str(step.get("id"))
        try:
            names, text = check_equation(str(content.get("symbolic", "")))
            if names & set(rounded_integer_symbols):
                raise ExpressionError("holds an integer rounded up from a bound")
            here = {name: known[name] for name in names & known.keys()}
            guard_equation_exponents(text, {n: to_number(v) for n, v in here.items()})
            rewrites = {a: b for a, b in aliases if a not in known and b not in known}
            left_over = in_child(_left_over, (step_id, text, names, here, rewrites), _DEADLINE_S)
        except ExpressionError as error:
            logger.info("residual not checkable step=%s: %s", step_id, error)
            not_checkable += 1
            continue
        checked += 1
        if left_over:
            mismatches.append((step_id, left_over))
    logger.info(
        "residual checked=%d not_checkable=%d mismatches=%d",
        checked,
        not_checkable,
        len(mismatches),
    )
    return ResidualReport(checked, not_checkable, tuple(mismatches))


def _aliases(steps: Sequence[Mapping[str, Any]]) -> list[tuple[str, str]]:
    """The symbol pairs the problem's simplification steps declare equal."""
    return [
        (str(old), str(new))
        for step in steps
        if step.get("entry_type") == "simplification"
        for old, new in ((step.get("content") or {}).get("substitution") or {}).items()
    ]


def _with_aliases(
    values: Mapping[str, sympy.Expr], aliases: Sequence[tuple[str, str]]
) -> dict[str, sympy.Expr]:
    known = dict(values)
    before = -1
    while len(known) > before:
        before = len(known)
        for one, other in (*aliases, *((b, a) for a, b in aliases)):
            if one not in known and other in known:
                known[one] = known[other]
    return known


def _left_over(
    step_id: str,
    text: str,
    names: frozenset[str],
    values: Mapping[str, sympy.Expr],
    rewrites: Mapping[str, str],
) -> str:
    """Empty when the equation holds, else what it came to."""
    symbols = {name: sympy.Symbol(name, real=True) for name in names}
    equation = parse_zero_form(
        text, entry_id=step_id, local_dict={**symbols, "Rational": sympy.Rational}
    )
    # Neither side of these has a value, but the two may cancel once they share a name.
    equation = equation.xreplace(
        {
            sympy.Symbol(old, real=True): sympy.Symbol(new, real=True)
            for old, new in rewrites.items()
        }
    )
    substitution = {symbols[name]: value for name, value in values.items()}
    terms = [term.subs(substitution) for term in sympy.Add.make_args(equation)]
    total = sympy.expand(sympy.Add(*terms))
    if not is_finite_real(total):
        raise ExpressionError(f"does not come to one real number: {total.free_symbols or total}")
    scale = max((abs(to_decimal(t)) for t in terms if is_finite_real(t)), default=Decimal(0))
    residual = abs(to_decimal(total))
    if residual <= _TOLERANCE * scale:
        return ""
    return f"left {residual:.3E} where the largest term is {scale:.3E}"
