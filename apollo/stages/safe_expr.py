"""The only way a model-written expression becomes something code can compute.

Text is parsed with ``ast.parse`` and walked against an allowlist; nothing here
evaluates Python, and nothing here imports SymPy, so the turn path can use it.
"""

from __future__ import annotations

import ast
import copy
import keyword
import math
import operator
from collections.abc import Callable, Collection, Iterator, Mapping
from dataclasses import dataclass, replace
from decimal import (
    Context,
    Decimal,
    DivisionByZero,
    InvalidOperation,
    Overflow,
    localcontext,
)
from fractions import Fraction

_MAX_CHARS = 400
_MAX_NODES = 150
_MAX_LITERAL = 1e15
_MAX_LITERAL_EXPONENT = 64
_MAX_EXPONENT = 2000
# Size caps on intermediate results: without them a short expression can cost
# seconds of big-integer work.
_MAX_BITS = 100_000
_MAX_DECIMAL_EXPONENT = 40_000

_ARITY = {
    name: 1
    for name in ("sqrt", "exp", "log", "ln", "sin", "cos", "tan", "asin", "acos", "atan")
    + ("Abs", "floor", "ceiling")
} | {"Min": 2, "Max": 2}
_CALCULUS_ARITY = {"limit": 3, "integrate": 2, "diff": 2, "Sum": 2}
_CONSTANTS = ("pi", "oo")
_PARSER_NAMES = ("Integer", "Float", "Rational", "Symbol", "Function", "True", "False", "None")
_PROBLEM_ONLY_LETTERS = "IENSOQ"

_PI = Decimal("3.14159265358979323846264338327950288419716939937510")
_BINARY: dict[type[ast.operator], Callable[..., Fraction | Decimal]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
}
_DECIMAL_FUNCTIONS: dict[str, Callable[[Decimal], Decimal]] = {
    "sqrt": Decimal.sqrt,
    "exp": Decimal.exp,
    "log": Decimal.ln,
    "ln": Decimal.ln,
}
_TRIG = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
}


class ExpressionError(ValueError):
    pass


def symbol_name_problem(name: str, *, problem_names: Collection[str] = ()) -> str | None:
    """Why ``name`` may not be declared as a symbol, or ``None`` when it may."""
    if not name.isidentifier() or not name.isascii():
        return "not an ASCII identifier"
    if name.startswith("_"):
        return "starts with an underscore"
    if keyword.iskeyword(name) or keyword.issoftkeyword(name):
        return "a Python keyword"
    if name in _ARITY or name in _CALCULUS_ARITY or name in _CONSTANTS:
        return "a reserved function or constant name"
    if name in _PARSER_NAMES:
        return "a reserved parser name"
    # Packaged problems use I and Q as targets; every declared name gets its own
    # Symbol, so these cannot turn into SymPy's objects.
    if len(name) == 1 and name in _PROBLEM_ONLY_LETTERS and name not in problem_names:
        return "reserved unless the problem itself uses it"
    return None


@dataclass(frozen=True)
class CheckedExpression:
    source: str
    tree: ast.expr
    names: frozenset[str]
    bound: frozenset[str]
    uses_calculus: bool
    literals: tuple[Fraction, ...]
    is_literal_only: bool


def check_expression(
    source: str, *, names: Collection[str], bound: Collection[str] = ()
) -> CheckedExpression:
    """Validate a script expression over the declared ``names``.

    ``bound`` are the variables of its limits, integrals, derivatives and sums.
    """
    if both := sorted(set(names) & set(bound)):
        raise ExpressionError(f"{both} declared both as an input and as a bound variable")
    if "=" in source:
        raise ExpressionError("'=' is not allowed: give the right-hand side only")
    tree = _parse(source)
    walker = _Walker(names=frozenset(names), bound=frozenset(bound))
    walker.walk(tree)
    _check_powers(tree, _literal_exponent, _MAX_LITERAL_EXPONENT)
    return CheckedExpression(
        source=source,
        tree=tree,
        names=frozenset(walker.used),
        bound=frozenset(bound),
        uses_calculus=walker.uses_calculus,
        literals=_literals(tree),
        is_literal_only=_is_literal_only(tree),
    )


def check_equation(symbolic: str) -> tuple[frozenset[str], str]:
    """Validate a stored reference equation before it may reach SymPy's parser.

    Returns its symbol names and ``lhs - (rhs)`` of the first equality, rebuilt
    from the validated tree.
    """
    parts = symbolic.split("=")
    text = f"({parts[0].strip()}) - ({parts[1].strip()})" if len(parts) > 1 else symbolic
    tree = _parse(text)
    walker = _Walker(names=None, bound=frozenset())
    walker.walk(tree)
    # Parsing computes every power without a symbol, calls and Rational included.
    _check_powers(tree, _known_exponent({}), _MAX_LITERAL_EXPONENT)
    return frozenset(walker.used), ast.unparse(tree)


def guard_exponents(checked: CheckedExpression, values: Mapping[str, Fraction | Decimal]) -> None:
    """Refuse exponents over 2000 once the known values are put in.

    The literal guard misses symbols: ``a**b`` with b = 1e7 runs for seconds.
    An exponent that depends on a bound variable or a calculus call has no value
    yet and is left to the killable evaluator.
    """

    def exponent(node: ast.expr) -> Fraction | Decimal | None:
        for part in ast.walk(node):
            if isinstance(part, ast.Name) and part.id in checked.bound:
                return None
            if isinstance(part, ast.Call) and _called(part) in _CALCULUS_ARITY:
                return None
        return _run(node, values)

    _check_powers(checked.tree, exponent, _MAX_EXPONENT)


def guard_equation_exponents(text: str, values: Mapping[str, Fraction | Decimal]) -> None:
    """``guard_exponents`` for the text ``check_equation`` returned.

    An exponent holding a symbol without a value is left alone.
    """
    _check_powers(_parse(text), _known_exponent(values), _MAX_EXPONENT)


def evaluate_exact(
    checked: CheckedExpression, values: Mapping[str, Fraction | Decimal]
) -> Fraction | Decimal:
    """The value without SymPy: a Fraction while exact, else a 50-digit Decimal."""
    if checked.uses_calculus:
        raise ExpressionError("calculus cannot be evaluated without SymPy")
    guard_exponents(checked, values)
    return _run(checked.tree, values)


def perturbations(checked: CheckedExpression) -> Iterator[tuple[str, CheckedExpression]]:
    """Likely slips, one at a time: a dropped square, a dropped factor of 1/2."""
    for node in ast.walk(checked.tree):
        kept = _without_slip(node)
        if kept is None:
            continue
        # The memo makes deepcopy put ``kept`` where ``node`` was.
        tree = copy.deepcopy(checked.tree, {id(node): copy.deepcopy(kept)})
        names = sorted({n.id for n in ast.walk(kept) if isinstance(n, ast.Name)} & checked.names)
        yield (
            ", ".join(names) or "a term",
            replace(
                checked,
                source=ast.unparse(tree),
                tree=tree,
                literals=_literals(tree),
                is_literal_only=_is_literal_only(tree),
            ),
        )


def _without_slip(node: ast.AST) -> ast.expr | None:
    if not isinstance(node, ast.BinOp):
        return None
    if isinstance(node.op, ast.Pow):
        return node.left if _is_number(node.right, 2) else None
    if _is_literal_only(node.left):
        if isinstance(node.op, ast.Mult) and _is_half(node.left):
            return node.right
        return None
    if isinstance(node.op, ast.Div):
        return node.left if _is_number(node.right, 2) else None
    if isinstance(node.op, ast.Mult) and _is_half(node.right):
        return node.left
    return None


def _is_number(node: ast.expr, number: float) -> bool:
    return isinstance(node, ast.Constant) and node.value == number


def _is_half(node: ast.expr) -> bool:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        return _is_number(node.left, 1) and _is_number(node.right, 2)
    return _is_number(node, 0.5)


def _parse(source: str) -> ast.expr:
    text = source.replace("^", "**").strip()
    if len(text) > _MAX_CHARS:
        raise ExpressionError(f"longer than {_MAX_CHARS} characters")
    try:
        return ast.parse(text, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError) as error:
        # CPython reports a too deeply nested expression as MemoryError.
        raise ExpressionError(f"not an expression: {error}") from error


def _called(node: ast.Call) -> str:
    return node.func.id if isinstance(node.func, ast.Name) else ""


def _is_literal_only(tree: ast.expr) -> bool:
    return not any(isinstance(node, ast.Name | ast.Call) for node in ast.walk(tree))


def _literals(tree: ast.expr) -> tuple[Fraction, ...]:
    return tuple(_literal(node) for node in ast.walk(tree) if isinstance(node, ast.Constant))


def _literal(node: ast.Constant) -> Fraction:
    # repr gives the shortest decimal, so 0.1 is 1/10 and not the binary float.
    return Fraction(repr(node.value))


class _Walker:
    """The allowlist. ``names=None`` is a stored equation: any identifier is a symbol."""

    def __init__(self, *, names: frozenset[str] | None, bound: frozenset[str]) -> None:
        self.names = names
        self.bound = bound
        self.used: set[str] = set()
        self.uses_calculus = False
        self._nodes = 0

    def walk(self, node: ast.expr, *, in_calculus: bool = False) -> None:
        self._nodes += 1
        if self._nodes > _MAX_NODES:
            raise ExpressionError(f"more than {_MAX_NODES} nodes")
        if isinstance(node, ast.BinOp):
            if type(node.op) not in _BINARY and not isinstance(node.op, ast.Pow):
                raise ExpressionError(f"operator {type(node.op).__name__} is not allowed")
            self.walk(node.left, in_calculus=in_calculus)
            self.walk(node.right, in_calculus=in_calculus)
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.UAdd | ast.USub):
            self.walk(node.operand, in_calculus=in_calculus)
        elif isinstance(node, ast.Constant):
            self._constant(node.value)
        elif isinstance(node, ast.Name):
            self._name(node.id, in_calculus)
        elif isinstance(node, ast.Call):
            self._call(node, in_calculus)
        else:
            raise ExpressionError(f"{type(node).__name__} is not allowed")

    def _constant(self, value: object) -> None:
        # type(), not isinstance: True is an int.
        # bool is an int.
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ExpressionError(f"literal {value!r} is not allowed")
        if abs(value) > _MAX_LITERAL:
            raise ExpressionError("numeric literal too large")

    def _name(self, name: str, in_calculus: bool) -> None:
        if name == "pi":
            return
        if in_calculus and (name == "oo" or name in self.bound):
            return
        if self.names is None:
            if name.startswith("_") or name in _ARITY or name in _CALCULUS_ARITY:
                raise ExpressionError(f"{name!r} cannot be a symbol")
        elif name not in self.names:
            raise ExpressionError(f"undeclared name {name!r}")
        self.used.add(name)

    def _call(self, node: ast.Call, in_calculus: bool) -> None:
        name = _called(node)
        if not name or node.keywords:
            raise ExpressionError("only plain calls to allowlisted functions")
        if self.names is not None and name in self.names | self.bound:
            raise ExpressionError(f"{name!r} is a symbol and cannot be called")
        if self.names is None and name == "Rational":
            self._rational(node.args)
        elif name in _CALCULUS_ARITY and self.bound:
            self._calculus(name, node.args)
        elif name in _ARITY:
            self._count(name, node.args, _ARITY[name])
            for argument in node.args:
                self.walk(argument, in_calculus=in_calculus)
        else:
            raise ExpressionError(f"function {name!r} is not allowed here")

    def _count(self, name: str, args: list[ast.expr], expected: int) -> None:
        if len(args) != expected:
            raise ExpressionError(f"{name} takes {expected} arguments")

    def _rational(self, args: list[ast.expr]) -> None:
        self._count("Rational", args, 2)
        for argument in args:
            inner = argument.operand if isinstance(argument, ast.UnaryOp) else argument
            if not (isinstance(inner, ast.Constant) and type(inner.value) is int):
                raise ExpressionError("Rational takes two integers")
            self.walk(argument)

    def _calculus(self, name: str, args: list[ast.expr]) -> None:
        """limit(f, x, a), diff(f, x), integrate(f, x or (x, a, b)), Sum(f, (x, a, b))."""
        self._count(name, args, _CALCULUS_ARITY[name])
        self.uses_calculus = True
        body, variable, *point = args
        limits: list[ast.expr] = []
        if isinstance(variable, ast.Tuple) and name in ("integrate", "Sum"):
            if len(variable.elts) != 3:
                raise ExpressionError(f"{name} limits are (variable, low, high)")
            variable, *limits = variable.elts
        elif name == "Sum":
            raise ExpressionError("Sum needs (variable, low, high)")
        if not (isinstance(variable, ast.Name) and variable.id in self.bound):
            raise ExpressionError(f"the variable of {name} must be a declared bound variable")
        for argument in (body, *limits, *point):
            self.walk(argument, in_calculus=True)


def _literal_exponent(node: ast.expr) -> Fraction | Decimal | None:
    return _run(node, {}) if _is_literal_only(node) else None


def _known_exponent(
    values: Mapping[str, Fraction | Decimal],
) -> Callable[[ast.expr], Fraction | Decimal | None]:
    def exponent(node: ast.expr) -> Fraction | Decimal | None:
        functions = {id(part.func) for part in ast.walk(node) if isinstance(part, ast.Call)}
        symbols = {
            part.id
            for part in ast.walk(node)
            if isinstance(part, ast.Name) and id(part) not in functions
        }
        return _run(node, values) if symbols - {"pi"} <= values.keys() else None

    return exponent


def _check_powers(
    node: ast.expr,
    exponent: Callable[[ast.expr], Fraction | Decimal | None],
    limit: int,
) -> float:
    """Refuse a power in an exponent and, along powers of powers, exponents over ``limit``.

    Returns the largest product of exponents under ``node``: (a**64)**64 is a**4096.
    """
    size = max(
        (
            _check_powers(child, exponent, limit)
            for child in ast.iter_child_nodes(node)
            if isinstance(child, ast.expr)
        ),
        default=1.0,
    )
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Pow):
        if any(isinstance(n, ast.Pow) for n in ast.walk(node.right)):
            raise ExpressionError("nested powers: a power inside an exponent")
        value = exponent(node.right)
        if value is not None:
            # Compared before float(): an exponent can be too big for one.
            if not -limit <= value <= limit or size * abs(float(value)) > limit:
                raise ExpressionError(f"exponent larger than {limit}")
            size *= max(abs(float(value)), 1.0)
    return size


def _run(node: ast.expr, values: Mapping[str, Fraction | Decimal]) -> Fraction | Decimal:
    context = Context(
        prec=50,
        Emax=_MAX_DECIMAL_EXPONENT,
        Emin=-_MAX_DECIMAL_EXPONENT,
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )
    try:
        with localcontext(context):
            return _value(node, values)
    except ExpressionError:
        raise
    except (ArithmeticError, ValueError) as error:
        raise ExpressionError(f"cannot evaluate: {type(error).__name__}: {error}") from error


def _value(node: ast.expr, values: Mapping[str, Fraction | Decimal]) -> Fraction | Decimal:
    """One node of an already validated arithmetic tree."""
    result: Fraction | Decimal
    if isinstance(node, ast.Constant):
        return _literal(node)
    if isinstance(node, ast.Name):
        if node.id == "pi":
            return _PI
        if node.id not in values:
            raise ExpressionError(f"no value for {node.id!r}")
        return _bounded(_exact(values[node.id]))
    if isinstance(node, ast.UnaryOp):
        operand = _value(node.operand, values)
        return -operand if isinstance(node.op, ast.USub) else operand
    if isinstance(node, ast.BinOp):
        left, right = _value(node.left, values), _value(node.right, values)
        if isinstance(node.op, ast.Pow):
            result = _power(left, right)
        elif isinstance(left, Fraction) and isinstance(right, Fraction):
            result = _BINARY[type(node.op)](left, right)
        else:
            result = _BINARY[type(node.op)](as_decimal(left), as_decimal(right))
        return _bounded(result)
    assert isinstance(node, ast.Call)
    name = _called(node)
    return _bounded(_apply(name, [_value(argument, values) for argument in node.args]))


def _apply(name: str, args: list[Fraction | Decimal]) -> Fraction | Decimal:
    if name == "Min":
        return min(args)
    if name == "Max":
        return max(args)
    argument = args[0]
    if name == "Rational":  # stored equations only
        return Fraction(argument) / Fraction(args[1])
    if name == "Abs":
        return -argument if argument < 0 else argument
    if name == "floor":
        return Fraction(math.floor(argument))
    if name == "ceiling":
        return Fraction(math.ceil(argument))
    if name in _TRIG:
        return Decimal(repr(_TRIG[name](float(argument))))
    return _DECIMAL_FUNCTIONS[name](as_decimal(argument))


def _power(base: Fraction | Decimal, exponent: Fraction | Decimal) -> Fraction | Decimal:
    if isinstance(base, Fraction) and isinstance(exponent, Fraction) and exponent.denominator == 1:
        if _bits(base) * abs(exponent.numerator) > _MAX_BITS:
            raise ExpressionError("result too large")
        return base**exponent.numerator
    return as_decimal(base) ** as_decimal(exponent)


def _bits(value: Fraction) -> int:
    return max(value.numerator.bit_length(), value.denominator.bit_length())


def _exact(value: Fraction | Decimal) -> Fraction:
    if isinstance(value, Decimal) and not (
        value.is_finite() and abs(value.adjusted()) <= _MAX_DECIMAL_EXPONENT
    ):
        raise ExpressionError("input value is not a finite number of ordinary size")
    return Fraction(value)


def as_decimal(value: Fraction | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(value.numerator) / Decimal(value.denominator)


def _bounded(value: Fraction | Decimal) -> Fraction | Decimal:
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ExpressionError("result is not finite")
    elif _bits(value) > _MAX_BITS:
        raise ExpressionError("result too large")
    return value
