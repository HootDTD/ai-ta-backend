"""The worked line of a numeric or symbolic check, printed from its validated tree.

SymPy's printer re-sorts terms, so the lines are written here in the order the
script wrote them. Everything returned is bare LaTeX, without delimiters.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Mapping
from decimal import Decimal, localcontext
from fractions import Fraction

from apollo.stages.numparse import normalise
from apollo.stages.rounding import format_value
from apollo.stages.safe_expr import CheckedExpression, ExpressionError

_MAX_NAME_CHARS = 40
_GREEK = (
    "alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa lambda mu "
    "nu xi pi varpi rho varrho sigma varsigma tau upsilon phi varphi chi psi omega "
    "Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega"
)
_NAME_COMMANDS = frozenset((_GREEK + " mathrm text bar hat vec dot prime infty").split())
_NAME_TOKEN = re.compile(r"\\(?P<command>[A-Za-z]+)|[A-Za-z0-9_^{}(),' ]")
_UNIT_TEXT = re.compile(r"[A-Za-z0-9$%°^*/(). -]*")

# How tightly a rendered piece holds together. An operand looser than its place
# needs is bracketed. OPEN is a limit or a sum, which has no end mark; SIGNED is
# a negative number or an integral.
_OPEN, _SUM, _SIGNED, _PRODUCT, _POWER, _ATOM = range(6)

_Piece = tuple[str, int]

_FUNCTIONS = {
    "sqrt": r"\sqrt{%s}",
    "exp": r"\exp\left(%s\right)",
    "log": r"\ln\left(%s\right)",
    "ln": r"\ln\left(%s\right)",
    "sin": r"\sin\left(%s\right)",
    "cos": r"\cos\left(%s\right)",
    "tan": r"\tan\left(%s\right)",
    "asin": r"\arcsin\left(%s\right)",
    "acos": r"\arccos\left(%s\right)",
    "atan": r"\arctan\left(%s\right)",
    "Abs": r"\left|%s\right|",
    "floor": r"\left\lfloor %s \right\rfloor",
    "ceiling": r"\left\lceil %s \right\rceil",
    "Min": r"\min\left(%s\right)",
    "Max": r"\max\left(%s\right)",
}


def check_latex_name(text: str) -> str | None:
    """What is wrong with a model-written LaTeX name, or ``None``."""
    if not text.strip():
        return "empty"
    if len(text) > _MAX_NAME_CHARS:
        return f"longer than {_MAX_NAME_CHARS} characters"
    position = depth = 0
    while position < len(text):
        token = _NAME_TOKEN.match(text, position)
        if token is None:
            return f"{text[position]!r} is not allowed"
        if (command := token["command"]) and command not in _NAME_COMMANDS:
            return f"command \\{command} is not allowed"
        depth += {"{": 1, "}": -1}.get(token[0], 0)
        if depth < 0:
            break
        position = token.end()
    if depth:
        return "unbalanced braces"
    if text.rstrip().endswith(("_", "^")):
        return "ends in a subscript or superscript mark"
    return None


def render_latex(checked: CheckedExpression, latex_names: Mapping[str, str]) -> str:
    """The symbolic expression, in written order."""
    return _Printer(checked.bound, latex_names, values=None).render(checked.tree)[0]


def worked_line(
    checked: CheckedExpression,
    *,
    symbol_latex: str,
    latex_names: Mapping[str, str],
    values: Mapping[str, Fraction | Decimal],
    value_text: str,
    unit: str | None,
) -> str:
    """``symbol = symbolic = substituted = value unit``; repeated parts are dropped."""
    substituted = _Printer(checked.bound, latex_names, values=values).render(checked.tree)[0]
    parts = [render_latex(checked, latex_names)]
    if substituted != parts[0]:
        parts.append(substituted)
    value = _with_unit(_scientific(value_text), unit)
    if value != parts[-1]:
        parts.append(value)
    return " = ".join([_checked_name(symbol_latex), *parts])


def _checked_name(latex: str) -> str:
    if problem := check_latex_name(latex):
        raise ExpressionError(f"LaTeX name {latex!r}: {problem}")
    return latex


def _scientific(text: str) -> str:
    mantissa, mark, exponent = text.partition("E")
    return rf"{mantissa} \times 10^{{{int(exponent)}}}" if mark else text


def _with_unit(value: str, unit: str | None) -> str:
    text = normalise(unit or "").strip()
    if not text:
        return value
    if not _UNIT_TEXT.fullmatch(text):
        raise ExpressionError(f"unit {unit!r} cannot be printed")
    money = text.startswith("$")
    if money:
        value, text = rf"\${value}", text[1:].strip()
    if text == "%":
        return rf"{value}\%"
    if not text:
        return value
    text = re.sub(r"\^\(?(-?\d+)\)?", r"^{\1}", text).replace("*", r"\cdot ")
    text = text.replace("°", r"{}^{\circ}").replace(" ", "~")
    text = text.replace("$", r"\$").replace("%", r"\%")
    return rf"{value}\ \mathrm{{{text}}}"


def _number(value: Fraction | Decimal, sig: int = 6) -> _Piece:
    if isinstance(value, Fraction):
        with localcontext(prec=50):
            value = Decimal(value.numerator) / Decimal(value.denominator)
    text = format_value(value, sig)
    if "E" in text:
        return _scientific(text), _SIGNED if value < 0 else _PRODUCT
    return text, _SIGNED if value < 0 else _ATOM


def _wrap(piece: _Piece, needed: int, *, signed_ok: bool = True) -> str:
    text, level = piece
    if level < needed or (not signed_ok and text.startswith("-")):
        return rf"\left({text}\right)"
    return text


class _Printer:
    """One walk of a tree ``safe_expr`` has validated. ``values=None`` prints symbols."""

    def __init__(
        self,
        bound: frozenset[str],
        latex_names: Mapping[str, str],
        *,
        values: Mapping[str, Fraction | Decimal] | None,
    ) -> None:
        self.bound = bound
        self.latex_names = latex_names
        self.values = values

    def render(self, node: ast.expr) -> _Piece:
        if isinstance(node, ast.Constant):
            # A literal keeps every digit the script wrote.
            return _number(Decimal(repr(node.value)), sig=17)
        if isinstance(node, ast.Name):
            return self._name(node.id)
        if isinstance(node, ast.UnaryOp):
            operand = self.render(node.operand)
            if isinstance(node.op, ast.UAdd):
                return operand
            return "-" + _wrap(operand, _SIGNED, signed_ok=False), _PRODUCT
        if isinstance(node, ast.BinOp):
            return self._binary(node)
        assert isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        return self._call(node.func.id, node.args)

    def _name(self, name: str) -> _Piece:
        if name == "pi":
            return r"\pi", _ATOM
        if name == "oo":
            return r"\infty", _ATOM
        if name in self.bound:
            default = name if len(name) == 1 else rf"\mathrm{{{name.replace('_', '')}}}"
            return _checked_name(self.latex_names.get(name, default)), _ATOM
        if self.values is None:
            latex = _checked_name(self.latex_names[name])
            # x' or x^* cannot take a second superscript unless grouped.
            return (f"{{{latex}}}" if "^" in latex or "'" in latex else latex), _ATOM
        if name not in self.values:
            raise ExpressionError(f"no value for {name!r}")
        return _number(self.values[name])

    def _binary(self, node: ast.BinOp) -> _Piece:
        left, right = self.render(node.left), self.render(node.right)
        if isinstance(node.op, ast.Div):
            return rf"\frac{{{left[0]}}}{{{right[0]}}}", _PRODUCT
        if isinstance(node.op, ast.Pow):
            return f"{_wrap(left, _ATOM)}^{{{right[0]}}}", _POWER
        if isinstance(node.op, ast.Mult):
            factors = _wrap(left, _PRODUCT), _wrap(right, _PRODUCT, signed_ok=False)
            return r" \cdot ".join(factors), _PRODUCT
        mark = "+" if isinstance(node.op, ast.Add) else "-"
        # A sum or a negative number after + or - keeps its own brackets.
        second = _wrap(right, _SIGNED, signed_ok=False)
        return f"{_wrap(left, _SUM)} {mark} {second}", _SUM

    def _call(self, name: str, args: list[ast.expr]) -> _Piece:
        if name in _FUNCTIONS:
            return _FUNCTIONS[name] % ", ".join(self.render(a)[0] for a in args), _ATOM
        body, variable, *point = args
        limits: list[ast.expr] = []
        if isinstance(variable, ast.Tuple):
            variable, *limits = variable.elts
        inner = self.render(body)
        x = self.render(variable)[0]
        ends = [self.render(end)[0] for end in (*limits, *point)]
        if name == "diff":
            return rf"\frac{{d}}{{d{x}}}\left({inner[0]}\right)", _PRODUCT
        term = _wrap(inner, _SIGNED)
        if name == "limit":
            return rf"\lim_{{{x} \to {ends[0]}}} {term}", _OPEN
        if name == "Sum":
            return rf"\sum_{{{x}={ends[0]}}}^{{{ends[1]}}} {term}", _OPEN
        sign = rf"\int_{{{ends[0]}}}^{{{ends[1]}}}" if ends else r"\int"
        return rf"{sign} {term} \, d{x}", _SIGNED
