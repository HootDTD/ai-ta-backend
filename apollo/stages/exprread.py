"""The reader for a student's expression in one variable, and for closed forms.

A tokenizer and a recursive-descent parser over a closed grammar; student text is
never evaluated. It is a reader, not a guesser: anything it cannot read in full,
or that has two plausible meanings, is ``None``.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import Decimal

from apollo.stages.numparse import MAX_TEXT_CHARS, normalise, unit_after
from apollo.stages.units import parse_unit

_MAX_EXPRESSION_CHARS = 600
_MAX_TOKENS = 300
_MAX_NESTING = 30
_MAX_EXPONENT = 1000
_MIN_POINTS = 5
_RELATIVE_TOLERANCE = 1e-6

_Node = Callable[[float], float]

_FUNCTIONS: dict[str, Callable[[float], float]] = {
    "sin": math.sin,
    "cos": math.cos,
    "tan": math.tan,
    "sec": lambda x: 1 / math.cos(x),
    "csc": lambda x: 1 / math.sin(x),
    "cot": lambda x: 1 / math.tan(x),
    "arcsin": math.asin,
    "arccos": math.acos,
    "arctan": math.atan,
    "asin": math.asin,
    "acos": math.acos,
    "atan": math.atan,
    "exp": math.exp,
    "ln": math.log,
    "log": math.log,
    "sqrt": math.sqrt,
    "abs": abs,
}
_INVERSES = {"sin": "arcsin", "cos": "arccos", "tan": "arctan"}
_CONSTANTS = {"pi": math.pi, "π": math.pi, "e": math.e}

_TOKEN = re.compile(
    r"""
    (?P<space>\s+)
  | (?P<number>(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?)
  | \\?(?P<word>[^\W\d_]+)
  | (?P<op>\*\*|[-+*/^()|√])
    """,
    re.VERBOSE,
)


class _Unreadable(Exception):
    pass


@dataclass(frozen=True)
class _Token:
    kind: str  # "number", "variable", "constant", "function" or "op"
    text: str
    spaced: bool


def _split_word(word: str, variable: str | None) -> list[tuple[str, str]]:
    """``"xe"`` as x, e; ``"lnx"`` as ln, x. Longest known name first."""
    names = {name: "function" for name in _FUNCTIONS}
    names |= {name: "constant" for name in _CONSTANTS}
    if variable:
        names[variable] = "variable"
    longest_first = sorted(names, key=len, reverse=True)
    parts: list[tuple[str, str]] = []
    position = 0
    while position < len(word):
        name = next((n for n in longest_first if word.startswith(n, position)), None)
        if name is None:
            raise _Unreadable
        parts.append((names[name], name))
        position += len(name)
    return parts


def _tokenize(text: str, variable: str | None) -> list[_Token]:
    tokens: list[_Token] = []
    position = 0
    spaced = False
    while position < len(text):
        match = _TOKEN.match(text, position)
        if match is None or len(tokens) > _MAX_TOKENS:
            raise _Unreadable
        position = match.end()
        if match["space"]:
            spaced = True
            continue
        if word := match["word"]:
            parts = _split_word(word, variable)
        elif number := match["number"]:
            parts = [("number", number)]
        else:
            parts = [("op", match["op"])]
        for kind, part in parts:
            tokens.append(_Token(kind, part, spaced))
            spaced = False
    if len(tokens) > _MAX_TOKENS:
        raise _Unreadable
    return tokens


def _constant(value: float) -> _Node:
    return lambda _: value


def _applied(function: Callable[[float], float], argument: _Node) -> _Node:
    return lambda x: function(argument(x))


def _raised(base: _Node, exponent: _Node) -> _Node:
    def power(x: float) -> float:
        y = exponent(x)
        if abs(y) > _MAX_EXPONENT:
            raise ValueError("exponent too large")
        return math.pow(base(x), y)

    return power


def _sum_of(terms: list[tuple[int, _Node]]) -> _Node:
    if len(terms) == 1 and terms[0][0] == 1:
        return terms[0][1]
    return lambda x: sum(sign * term(x) for sign, term in terms)


def _product_of(factors: list[tuple[bool, _Node]]) -> _Node:
    """Factors left to right, each multiplied or (``True``) divided into the result."""
    if len(factors) == 1:
        return factors[0][1]

    def product(x: float) -> float:
        value = 1.0
        for divides, factor in factors:
            value = value / factor(x) if divides else value * factor(x)
        return value

    return product


class _Parser:
    def __init__(self, tokens: list[_Token]) -> None:
        self._tokens = tokens
        self._position = 0
        self._depth = 0
        self._open_bars = 0

    def parse(self) -> _Node:
        node = self._sum()
        if self._position != len(self._tokens):
            raise _Unreadable
        return node

    def _peek(self, ahead: int = 0) -> _Token | None:
        index = self._position + ahead
        return self._tokens[index] if index < len(self._tokens) else None

    def _next_is(self, *texts: str) -> bool:
        token = self._peek()
        return token is not None and token.text in texts

    def _take(self) -> _Token:
        token = self._peek()
        if token is None:
            raise _Unreadable
        self._position += 1
        return token

    def _expect(self, text: str) -> None:
        if self._take().text != text:
            raise _Unreadable

    def _nested(self, parse: Callable[[], _Node]) -> _Node:
        self._depth += 1
        if self._depth > _MAX_NESTING:
            raise _Unreadable
        node = parse()
        self._depth -= 1
        return node

    def _sum(self) -> _Node:
        terms = [(1, self._product())]
        while self._next_is("+", "-"):
            sign = 1 if self._take().text == "+" else -1
            terms.append((sign, self._product()))
        return _sum_of(terms)

    def _product(self) -> _Node:
        factors = [(False, self._unary())]
        while True:
            if self._next_is("*", "/"):
                divides = self._take().text == "/"
                factors.append((divides, self._unary()))
            elif self._starts_implicit_factor():
                # "1/2x" may mean (1/2)x or 1/(2x).
                if factors[-1][0]:
                    raise _Unreadable
                factors.append((False, self._power()))
            else:
                return _product_of(factors)

    def _starts_implicit_factor(self) -> bool:
        token = self._peek()
        if token is None:
            return False
        if token.kind in ("variable", "constant", "function") or token.text in ("(", "√"):
            return True
        # Inside bars the next bar closes them.
        return token.text == "|" and not self._open_bars

    def _unary(self) -> _Node:
        return self._nested(self._signed)

    def _signed(self) -> _Node:
        if self._next_is("-"):
            self._take()
            return _sum_of([(-1, self._unary())])
        if self._next_is("+"):
            self._take()
            return self._unary()
        return self._power()

    def _power(self) -> _Node:
        base = self._primary()
        if not self._next_is("^", "**"):
            return base
        self._take()
        self._reject_glued_exponent()
        return _raised(base, self._unary())

    def _reject_glued_exponent(self) -> None:
        """``e^2x`` may mean e^(2x) or (e^2)x, so it is not read."""
        ahead = 1 if self._next_is("+", "-") else 0
        number, after = self._peek(ahead), self._peek(ahead + 1)
        if number and number.kind == "number" and after:
            if after.kind == "variable" and not after.spaced:
                raise _Unreadable

    def _primary(self) -> _Node:
        token = self._take()
        if token.kind == "number":
            return _constant(float(token.text))
        if token.kind == "variable":
            return lambda x: x
        if token.kind == "constant":
            return _constant(_CONSTANTS[token.text])
        if token.kind == "function":
            return self._call(token.text)
        if token.text == "(":
            node = self._sum()
            self._expect(")")
            return node
        if token.text == "|":
            self._open_bars += 1
            node = self._sum()
            self._expect("|")
            self._open_bars -= 1
            return _applied(abs, node)
        if token.text == "√":
            return _applied(math.sqrt, self._nested(self._primary))
        raise _Unreadable

    def _call(self, name: str) -> _Node:
        """``sin x``, ``sin(x)``, ``sin^2 x``, ``sin^-1 x``."""
        power = None
        if self._next_is("^", "**"):
            self._take()
            power = self._function_power()
            if power == -1 and name in _INVERSES:
                name, power = _INVERSES[name], None
            elif power < 0:
                raise _Unreadable
        argument = self._primary() if self._next_is("(", "|") else self._bare_argument()
        node = _applied(_FUNCTIONS[name], argument)
        return node if power is None else _raised(node, _constant(power))

    def _function_power(self) -> int:
        bracketed = self._next_is("(")
        if bracketed:
            self._take()
        sign = 1
        if self._next_is("-"):
            self._take()
            sign = -1
        digits = self._take().text
        if not digits.isdigit():
            raise _Unreadable
        if bracketed:
            self._expect(")")
        return sign * int(digits)

    def _bare_argument(self) -> _Node:
        """``sin 2x`` takes 2x; ``sin x cos x`` and ``sin x e^x`` stop after x."""
        first = self._peek()
        if first is None or first.kind not in ("number", "variable", "constant"):
            raise _Unreadable
        factors = [(False, self._power())]
        while (token := self._peek()) and (token.kind == "variable" or token.text in ("pi", "π")):
            factors.append((False, self._power()))
        return _product_of(factors)


def _last_side(text: str, separators: str) -> str:
    """What follows the last ``=`` (or other separator), without end punctuation."""
    if len(text) > MAX_TEXT_CHARS:
        return ""
    # The outer brackets keep "\frac{1}{2}x" from reading like the ambiguous "1/2x".
    plain = normalise(text, fraction=r"((\1)/(\2))")
    return re.split(f"[{separators}]", plain)[-1].strip().rstrip(".,;").rstrip()


def _compile(expression: str, variable: str | None) -> tuple[_Node, list[_Token]] | None:
    if not 0 < len(expression) <= _MAX_EXPRESSION_CHARS:
        return None
    try:
        tokens = _tokenize(expression, variable)
        return _Parser(tokens).parse(), tokens
    except _Unreadable:
        return None


def read_expression(text: str, variable: str) -> Callable[[float], float] | None:
    """A function of ``variable`` for the student's expression, or ``None``.

    Reads what follows the last ``=`` and ignores a trailing ``+ C``. ``log`` is
    the natural log. The function raises only ``ValueError`` or
    ``ArithmeticError``, and may return a non-finite float.
    """
    expression = _last_side(text, "=")
    if variable not in ("c", "C"):
        expression = re.sub(r"\+\s*[Cc]$", "", expression).rstrip()
    compiled = _compile(expression, variable)
    return compiled[0] if compiled else None


def _is_unit(text: str) -> bool:
    if not text or parse_unit(text) is not None:
        return True
    # Otherwise the "pi" of "sqrt(2)/2 pi" would pass for an unknown unit.
    if text in _FUNCTIONS or text in _CONSTANTS:
        return False
    unit_text, _, unknown, _ = unit_after(text, False)
    return unknown and unit_text == text


def _closed_form(expression: str) -> Decimal | None:
    compiled = _compile(expression, None)
    if compiled is None:
        return None
    node, tokens = compiled
    # Plain numbers and arithmetic are the number reader's: it keeps their precision.
    if not any(t.kind in ("constant", "function") or t.text == "√" for t in tokens):
        return None
    try:
        value = node(0.0)
    except (ValueError, ArithmeticError):
        return None
    return Decimal(repr(value)) if math.isfinite(value) else None


def read_constant(text: str) -> tuple[Decimal, str] | None:
    """(value, unit text) of a closed form such as ``pi/16`` or ``sqrt(392.4) m/s``.

    Only when all that follows the last ``=``/``≈`` (or the whole message) is
    the expression and at most a unit, so prose that mentions pi is not one.
    """
    span = _last_side(text, "=≈")
    if len(span) > _MAX_EXPRESSION_CHARS:
        return None
    # The longest expression whose remainder is a unit.
    splits = [len(span), *(m.start() for m in reversed(list(re.finditer(r"[\s%°]", span))))]
    for split in splits:
        unit = span[split:].strip()
        if _is_unit(unit) and (value := _closed_form(span[:split].rstrip())) is not None:
            return value, unit
    return None


def _finite(fn: Callable[[float], float], x: float) -> float | None:
    try:
        value = fn(x)
    except (ValueError, ArithmeticError):
        return None
    return value if math.isfinite(value) else None


def matches_samples(
    fn: Callable[[float], float],
    samples: Sequence[tuple[float, Decimal]],
    *,
    up_to_constant: bool,
) -> bool | None:
    """Whether ``fn`` takes the expected values at the sample points.

    ``up_to_constant`` compares changes from the first evaluable point. ``None``
    when ``fn`` has a finite value at fewer than 5 of the points.
    """
    pairs = [
        (value, float(expected)) for x, expected in samples if (value := _finite(fn, x)) is not None
    ]
    if len(pairs) < _MIN_POINTS:
        return None
    if up_to_constant:
        first, first_expected = pairs[0]
        pairs = [(value - first, expected - first_expected) for value, expected in pairs]
    floor = 1e-9 * max(abs(expected) for _, expected in pairs)
    return all(
        math.isclose(value, expected, rel_tol=_RELATIVE_TOLERANCE, abs_tol=floor)
        for value, expected in pairs
    )
