"""SymPy over validated script expressions: values, tolerances and symbolic checks.

Authoring-time only: no request handler may import this module. SymPy objects
are built from the tree ``safe_expr`` validated, never from text, and calculus
runs in a child process that is killed at a deadline.
"""

from __future__ import annotations

import ast
import copy
import multiprocessing
from collections.abc import Callable, Collection, Mapping
from dataclasses import replace
from decimal import Decimal, localcontext
from fractions import Fraction
from typing import Any, Literal

import sympy
from sympy.calculus.accumulationbounds import AccumulationBounds

from apollo.stages.rounding import CARRY_SIG_FIGS, half_unit
from apollo.stages.safe_expr import (
    CheckedExpression,
    ExpressionError,
    evaluate_exact,
    guard_exponents,
)

_DEADLINE_S = 5.0
# A spawned child imports SymPy afresh before it can start.
_SPAWN_ALLOWANCE_S = 20.0

_BINARY: dict[type[ast.operator], Callable[[Any, Any], Any]] = {
    ast.Add: lambda a, b: a + b,
    ast.Sub: lambda a, b: a - b,
    ast.Mult: lambda a, b: a * b,
    ast.Div: lambda a, b: a / b,
    ast.Pow: lambda a, b: a**b,
}
_FUNCTIONS: dict[str, Callable[..., Any]] = {
    "sqrt": sympy.sqrt,
    "exp": sympy.exp,
    "log": sympy.log,
    "ln": sympy.log,
    "sin": sympy.sin,
    "cos": sympy.cos,
    "tan": sympy.tan,
    "asin": sympy.asin,
    "acos": sympy.acos,
    "atan": sympy.atan,
    "Abs": sympy.Abs,
    "floor": sympy.floor,
    "ceiling": sympy.ceiling,
    "Min": sympy.Min,
    "Max": sympy.Max,
    "limit": sympy.limit,
    "diff": sympy.diff,
    "integrate": sympy.integrate,
    "Sum": lambda term, limits: sympy.Sum(term, limits).doit(),
}
_TRIG = frozenset({"sin", "cos", "tan", "asin", "acos", "atan"})
_NO_DERIVATIVE = frozenset({"floor", "ceiling", "Abs", "Min", "Max"})
_UNFINISHED = (
    sympy.nan,
    sympy.zoo,
    sympy.oo,
    -sympy.oo,
    sympy.Integral,
    sympy.Limit,
    sympy.Sum,
    sympy.Derivative,
    AccumulationBounds,
)
# No declared name starts with an underscore, so this cannot collide.
_PI_NAME = "_pi"


def exact(value: object) -> sympy.Rational:
    """The number as it was written: 0.005 is 1/200, not the binary float."""
    return sympy.Rational(str(value))


def to_decimal(value: sympy.Expr, digits: int = 30) -> Decimal:
    """A finite real SymPy number as a Decimal."""
    if value.is_Rational:
        with localcontext(prec=digits):
            return Decimal(int(value.p)) / Decimal(int(value.q))
    # A real result can carry a vanishing imaginary part from evalf.
    real, _ = value.evalf(digits).as_real_imag()
    return Decimal(str(real))


def exact_text(value: sympy.Expr) -> str:
    """The exact form, or 30 digits when that is too long to store."""
    try:
        text = str(value)
    except ValueError:  # over Python's limit on digits in an int-to-str
        return str(to_decimal(value))
    return text if len(text) <= 200 else str(to_decimal(value))


def to_sympy(checked: CheckedExpression, symbols: Mapping[str, sympy.Expr]) -> sympy.Expr:
    """Build the expression, putting ``symbols[name]`` in for each name.

    Bound variables not in ``symbols`` become real symbols of their own name.
    """
    scope = {name: sympy.Symbol(name, real=True) for name in checked.bound} | dict(symbols)

    def build(node: ast.expr) -> Any:
        if isinstance(node, ast.Constant):
            return exact(repr(node.value))
        if isinstance(node, ast.Name):
            if node.id == "pi":
                return sympy.pi
            if node.id == "oo":
                return sympy.oo
            return scope[node.id]
        if isinstance(node, ast.UnaryOp):
            operand = build(node.operand)
            return -operand if isinstance(node.op, ast.USub) else operand
        if isinstance(node, ast.BinOp):
            return _BINARY[type(node.op)](build(node.left), build(node.right))
        if isinstance(node, ast.Tuple):
            return tuple(build(part) for part in node.elts)
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        return _FUNCTIONS[node.func.id](*(build(argument) for argument in node.args))

    return build(checked.tree)


def evaluate(
    checked: CheckedExpression,
    values: Mapping[str, sympy.Expr],
    *,
    deadline_s: float = _DEADLINE_S,
) -> sympy.Expr:
    """The one finite real number the expression comes to, or ``ExpressionError``."""
    if missing := sorted(checked.names - values.keys()):
        raise ExpressionError(f"no value for {', '.join(map(repr, missing))}")
    numbers = {name: _number(values[name]) for name in checked.names}
    if checked.uses_calculus:
        guard_exponents(checked, numbers)
        return _in_child(_result, (checked, dict(values)), deadline_s)
    # Also a gate: exp(exp(exp(100))) overflows here but hangs inside SymPy.
    evaluate_exact(checked, numbers)
    return _result(checked, values)


def rounding_tolerance(
    checked: CheckedExpression,
    values: Mapping[str, sympy.Expr],
    derived_names: Collection[str],
) -> Decimal:
    """How far rounding what the student worked out can move the result (rule 10).

    ``derived_names`` are the inputs they had to work out themselves.
    """
    derived = checked.names & set(derived_names)
    # pi outside a trig argument is one more rounded input: 3.14 for pi is
    # rounding, and r = 12 then gives 452.16 against 452.389.
    tree, replaced = _name_pi(checked.tree)
    if replaced:
        # Inside one it is left exact: in sin(theta*pi/180) the allowance would
        # be 0.14 percent, wide enough to accept a wrong value of g.
        checked = replace(checked, tree=tree, names=checked.names | {_PI_NAME})
        values = {**values, _PI_NAME: sympy.pi}
        derived = derived | {_PI_NAME}
    if not derived:
        return Decimal(0)
    base = to_decimal(evaluate(checked, values))
    tolerance = Decimal(0)
    for name in sorted(derived):
        value = to_decimal(values[name])
        unit = half_unit(value, CARRY_SIG_FIGS)
        if unit == 0:
            continue
        slope = _slope(checked, values, name)
        if slope is None:
            tolerance += _largest_change(checked, values, name, unit, base)
        else:
            tolerance += abs(slope) * unit
    return tolerance


def sample_points(lo: float, hi: float) -> tuple[float, ...]:
    return tuple(lo + (hi - lo) * step / 8 for step in range(1, 8))


def verify_symbolic(
    checked: CheckedExpression,
    of: CheckedExpression,
    *,
    kind: Literal["derivative_equals", "equals"],
    variable: str,
    values: Mapping[str, sympy.Expr],
    domain: tuple[float, float],
) -> tuple[tuple[float, Decimal], ...]:
    """Confirm the expression, or its derivative, equals ``of`` across ``domain``.

    Returns the expression's own value at each sample point.
    """
    arguments = (checked, of, kind, variable, dict(values), domain)
    return _in_child(_symbolic_samples, arguments, _DEADLINE_S)


def _symbolic_samples(
    checked: CheckedExpression,
    of: CheckedExpression,
    kind: str,
    variable: str,
    values: Mapping[str, sympy.Expr],
    domain: tuple[float, float],
) -> tuple[tuple[float, Decimal], ...]:
    symbol = sympy.Symbol(variable, real=True)
    scope = {**values, variable: symbol}
    function = to_sympy(checked, scope)
    compared = sympy.diff(function, symbol) if kind == "derivative_equals" else function
    target = to_sympy(of, scope)
    samples = []
    for point in sample_points(*domain):
        at = exact(point)
        here = [part.subs(symbol, at) for part in (function, compared, target)]
        if not all(_is_finite_real(number) for number in here):
            raise ExpressionError(
                f"undefined or not real at {variable} = {point}: choose another domain"
            )
        value, got, wanted = (to_decimal(number) for number in here)
        # The absolute allowance is evalf noise where both sides are zero.
        allowed = max(Decimal("1e-9") * max(abs(got), abs(wanted)), Decimal("1e-20"))
        if abs(got - wanted) > allowed:
            what = "its derivative" if kind == "derivative_equals" else "the expression"
            raise ExpressionError(f"{what} does not equal {of.source!r} at {variable} = {point}")
        samples.append((point, value))
    return tuple(samples)


def _number(value: sympy.Expr) -> Fraction | Decimal:
    if value.is_Rational:
        return Fraction(int(value.p), int(value.q))
    return to_decimal(value)


def _is_finite_real(value: sympy.Expr) -> bool:
    if value.free_symbols or value.has(*_UNFINISHED):
        return False
    real = value.is_real
    if real is None:
        real = value.evalf(30, chop=True).is_real
    return real is True


def _result(checked: CheckedExpression, values: Mapping[str, sympy.Expr]) -> sympy.Expr:
    try:
        value = to_sympy(checked, values)
        finite = _is_finite_real(value)
    except Exception as error:  # SymPy raises many types; each means "no value"
        raise ExpressionError(f"cannot evaluate: {type(error).__name__}: {error}") from error
    if not finite:
        raise ExpressionError(f"not one finite real number: {checked.source!r}")
    return value


def _name_pi(tree: ast.expr) -> tuple[ast.expr, bool]:
    """A copy of ``tree`` with each ``pi`` outside a trig argument renamed."""
    tree = copy.deepcopy(tree)
    replaced = False
    pending: list[ast.AST] = [tree]
    while pending:
        node = pending.pop()
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _TRIG:
            continue
        if isinstance(node, ast.Name) and node.id == "pi":
            node.id = _PI_NAME
            replaced = True
        pending.extend(ast.iter_child_nodes(node))
    return tree, replaced


def _slope(
    checked: CheckedExpression, values: Mapping[str, sympy.Expr], name: str
) -> Decimal | None:
    """d(expression)/d(name) at ``values``, or ``None`` where it has no number."""
    called = {
        node.func.id
        for node in ast.walk(checked.tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    }
    if checked.uses_calculus or called & _NO_DERIVATIVE:
        return None
    symbols = {key: sympy.Symbol(key, real=True) for key in values}
    derivative = sympy.diff(to_sympy(checked, symbols), symbols[name])
    at = derivative.subs({symbols[key]: value for key, value in values.items()})
    return to_decimal(at) if _is_finite_real(at) else None


def _largest_change(
    checked: CheckedExpression,
    values: Mapping[str, sympy.Expr],
    name: str,
    unit: Decimal,
    base: Decimal,
) -> Decimal:
    largest = Decimal(0)
    for step in (unit, -unit):
        try:
            moved = evaluate(checked, {**values, name: values[name] + exact(step)})
        except ExpressionError:
            continue  # that side of the input is outside the expression's domain
        largest = max(largest, abs(to_decimal(moved) - base))
    return largest


def _child(
    sender: Any, job: Callable[..., Any], arguments: tuple[Any, ...]
) -> None:  # pragma: no cover
    try:
        sender.send(("ok", job(*arguments)))
    except BaseException as error:  # noqa: BLE001 - reported to the parent
        sender.send(("error", str(error) or type(error).__name__))
    finally:
        sender.close()


def _in_child(job: Callable[..., Any], arguments: tuple[Any, ...], deadline_s: float) -> Any:
    fork = "fork" in multiprocessing.get_all_start_methods()
    context: Any = multiprocessing.get_context("fork" if fork else "spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(target=_child, args=(sender, job, arguments), daemon=True)
    process.start()
    sender.close()
    try:
        if not receiver.poll(deadline_s + (0 if fork else _SPAWN_ALLOWANCE_S)):
            raise ExpressionError(f"evaluation timed out after {deadline_s} s")
        try:
            status, payload = receiver.recv()
        except EOFError:
            process.join(1)
            raise ExpressionError(
                f"evaluation process exited without a result (code {process.exitcode})"
            ) from None
    finally:
        receiver.close()
        _stop(process)
    if status != "ok":
        raise ExpressionError(payload)
    return payload


def _stop(process: Any) -> None:
    process.join(0.25)
    if process.is_alive():
        process.terminate()
        process.join(0.25)
    if process.is_alive():  # pragma: no cover - terminate is enough where CI runs
        process.kill()
        process.join()
