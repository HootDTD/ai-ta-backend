"""Reading numbers out of a student's free text.

A fixed tokenizer over normalised text; student text is never evaluated. A
value is as written: scale words, currency and percent are in its ``unit``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext

from apollo.stages.units import CURRENCY_DIMS, NO_DIMS, Unit, parse_unit

MAX_TEXT_CHARS = 8000
# A longer run of digits is not an answer, and its trailing zeros would give one
# reading each.
_MAX_DIGITS = 49

_SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹⁻⁺"
_SUBSCRIPTS = "₀₁₂₃₄₅₆₇₈₉"
_CHARACTERS = str.maketrans(
    {
        **dict.fromkeys("\u00a0\u2007\u2008\u2009\u202f", " "),
        "\u2212": "-",
        "\u2013": "-",
        **dict.fromkeys("×·⋅∙", "*"),
    }
)
_LATEX_TEXT = (
    (re.compile(r"\\(?:left|right)(?![A-Za-z])|\\!"), ""),
    (re.compile(r"\\[,;: ]"), " "),
    (re.compile(r"\{,\}"), ","),
    (re.compile(r"\\(?:times|cdot)(?![A-Za-z])"), "*"),
    (re.compile(r"\\approx(?![A-Za-z])"), "≈"),
    (re.compile(r"\\(ln|log|sin|cos|tan|exp|pi)(?![A-Za-z])"), r"\1"),
    (re.compile(r"\\%"), "%"),
)
# Applied innermost braces first, until nothing changes.
_LATEX_GROUPS = (
    (re.compile(r"\\(?:text|mathrm)\s*\{([^{}]*)\}"), r" \1"),
    (re.compile(r"\^\s*\{([^{}]*)\}"), r"^(\1)"),
    (re.compile(r"_\{([^{}]*)\}"), r"_\1"),
    (re.compile(r"\\sqrt\s*\{([^{}]*)\}"), r"sqrt(\1)"),
)
_LATEX_FRACTION = re.compile(r"\\[dt]?frac\s*\{([^{}]*)\}\s*\{([^{}]*)\}")
_MAX_NESTING = 10
_ESCAPED_DOLLAR = "\x00"
# Pandoc's rule for math delimiters, so that "$560 and $580" stays currency.
_MATH = re.compile(r"\$(?=[^\s$])([^$\n]*)(?<=[^\s$])\$(?!\d)")


def normalise(text: str, *, fraction: str = r"(\1)/(\2)") -> str:
    """Plain characters and the small LaTeX subset students type, undone.

    ``fraction`` is what a LaTeX ``\\frac`` becomes.
    """
    plain = re.sub(
        f"[{_SUPERSCRIPTS}]+",
        lambda m: "^" + m[0].translate(str.maketrans(_SUPERSCRIPTS, "0123456789-+")),
        text.translate(_CHARACTERS),
    )
    plain = re.sub(
        f"[{_SUBSCRIPTS}]+",
        lambda m: "_" + m[0].translate(str.maketrans(_SUBSCRIPTS, "0123456789")),
        plain,
    )
    plain = plain.replace("\x00", "").replace(r"\$", _ESCAPED_DOLLAR)
    for pattern, replacement in _LATEX_TEXT:
        plain = pattern.sub(replacement, plain)
    for _ in range(_MAX_NESTING):
        before = plain
        for pattern, replacement in (*_LATEX_GROUPS, (_LATEX_FRACTION, fraction)):
            plain = pattern.sub(replacement, plain)
        if plain == before:
            break
    plain = _MATH.sub(r"\1", plain.replace("$$", "")).replace(_ESCAPED_DOLLAR, "$")
    return re.sub(" {2,}", " ", plain)


@dataclass(frozen=True)
class NumberReading:
    """One written number.

    ``readings`` holds (value, quantum) alternatives, most likely first; the
    quantum is the place value of the last written digit, 0 for an exact
    fraction. ``start`` and ``end`` index the normalised text.
    """

    readings: tuple[tuple[Decimal, Decimal], ...]
    raw: str
    start: int
    end: int
    exact: bool
    percent: bool
    unit: Unit | None
    unit_text: str
    unit_unknown: bool


_NUMBER = re.compile(
    r"""
    (?P<sign>-|\+)?\ ?(?:(?P<currency>\$\ ?)(?P<late_sign>-)?)?
    # not glued to a name or a longer number, and not an exponent ("s^-1")
    (?<![A-Za-z_\d.^])(?<!\^-)(?<!\^\+)(?<!\^\()(?<!\^\(-)(?<!\^\(\+)
    (?:
        10\^\(?(?P<power>[-+]?\d{1,3})(?!\d)\)?
      | (?:
            (?P<whole>\d{1,3}(?:[,\ ]\d{3})+(?!\d)|\d+)
            # "375,56" is a decimal comma; "1,2,3" is a list.
            (?P<fraction>\.\d+|,(?<!\d,\d,)(?<!\d,\d\d,)\d+(?!,\d))?
          | (?P<bare>\.\d+)
        )
        (?!(?:st|nd|rd|th)\b)
        (?:
            [eE](?P<exponent>[-+]?\d{1,3})(?!\d)
          | \ ?[xX*]\ ?10\ ?(?:\^|\*\*)\ ?\(?(?P<times>[-+]?\d{1,3})(?!\d)\)?
        )?
    )
    (?P<percent>\ ?%|\ ?per\ ?cent(?:age\ points?)?\b)?
    """,
    re.VERBOSE,
)
_DENOMINATOR = re.compile(r"\ ?/\ ?(\d{1,49})(?!\d|[.,]\d)(?P<percent>\ ?%)?")
_PAREN_FRACTION = re.compile(r"\((-?\d{1,49})\)/\((\d{1,49})\)")

_WORD = r"[A-Za-z$°]+(?:\^(?:\(-?\d\)|-?\d)|-?\d(?!\d))?"
_UNIT_TOKEN = re.compile(
    rf"\ ?(?!/\ ?units?\b)(/?\ ?{_WORD}(?:\ ?[*/]\ ?(?!units?\b)"
    # A ")" belongs to the unit only when the unit opened it: "(4 m/s)".
    rf"(?:\({_WORD}(?:\ ?[*/\ ]\ ?{_WORD})*\)|\(?{_WORD}))*)"
)
_MAX_UNIT_TOKENS = 5
_SHORT_WORDS = frozenset(
    "a all am an and any are as at be but by can did do due eg for fee get go got had has he how "
    "i ie if in is it its me my net new no not now of off ok on one or our out per pm set so tax "
    "the then to too two up us use via vs was way we who why yes yet you".split()
)
_FOREIGN_UNIT_WORDS = frozenset(
    "feet foot inch inches mile miles pound pounds gallon gallons celsius fahrenheit".split()
)


def prepare(text: str) -> str:
    """The text numbers are read from: normalised, with "(1)/(2)" as "1/2".

    ``NumberReading.start`` and ``end`` index it.
    """
    return _PAREN_FRACTION.sub(
        lambda m: (" " if m.string[: m.start()][-1:].isalnum() else "") + f"{m[1]}/{m[2]}",
        normalise(text[:MAX_TEXT_CHARS]),
    )


def _is_binary_minus(text: str, sign_at: int) -> bool:
    before = sign_at - 1
    while before >= 0 and text[before] == " ":
        before -= 1
    if before < 0:
        return False
    previous = text[before]
    if previous.isdigit() or previous in ")]%":
        return True
    # "x - 5" and "a-5" subtract; "is -5" does not.
    spaced_before, spaced_after = before < sign_at - 1, text[sign_at + 1 : sign_at + 2] == " "
    return previous.isalpha() and (spaced_after or not spaced_before)


def unit_after(tail: str, currency: bool) -> tuple[str, Unit | None, bool, int]:
    """(unit text, unit, unknown, characters used) for the text after a number."""
    tokens: list[tuple[str, int]] = []
    position = 0
    while len(tokens) < _MAX_UNIT_TOKENS:
        match = _UNIT_TOKEN.match(tail, position)
        if match is None:
            break
        position = match.end()
        tokens.append((match[1], position))

    found, text, used = None, "", 0
    for count in range(len(tokens), 0, -1):
        candidate = " ".join(token for token, _ in tokens[:count])
        found = parse_unit(candidate)
        if found is not None:
            text, used = candidate.strip(), tokens[count - 1][1]
            break

    unknown = ""
    if found is None and tokens:
        first = tokens[0][0].strip()
        lowered = first.lower()
        if (
            # "-" only occurs as a power: "ms-1".
            any(mark in first for mark in "/^°-")
            or lowered in _FOREIGN_UNIT_WORDS
            or (len(first) <= 3 and lowered not in _SHORT_WORDS)
        ):
            unknown = first

    if currency and not unknown:
        if found is not None and found.dims not in (NO_DIMS, CURRENCY_DIMS):
            # "$5 per hour" is a price; "$5m" must not become dollar metres.
            if not text.startswith(("/", "per ")):
                return text, None, True, used
        if found is None or found.dims != CURRENCY_DIMS:
            text = f"$ {text}".strip()
            found = parse_unit(text)
    if unknown:
        # Used up to here, so the "1" of an unread "ms-1" is not a second number.
        return unknown, None, True, tokens[0][1]
    return text, found, False, used


def _quanta(whole: str, fraction: str, exponent: int) -> list[Decimal]:
    if fraction:
        return [Decimal(1).scaleb(exponent - len(fraction))]
    significant = whole.rstrip("0")
    zeros = len(whole) - len(significant) if significant else 0
    return [Decimal(1).scaleb(exponent + place) for place in range(zeros + 1)]


def _written_readings(match: re.Match[str], sign: int) -> tuple[tuple[Decimal, Decimal], ...]:
    if power := match["power"]:
        value = Decimal(1).scaleb(int(power))
        return ((value * sign, value),)
    whole = match["whole"] or "0"
    fraction = (match["fraction"] or match["bare"] or "")[1:]
    exponent = int(match["exponent"] or match["times"] or 0)
    wholes = [re.sub("[, ]", "", whole)]
    if " " in whole:
        # "section 2 162 555 Pa": also read it without the leading group or groups.
        groups = whole.split(" ")
        wholes += [
            "".join(groups[start:]).replace(",", "")
            for start in range(1, len(groups))
            if not groups[start].startswith("0")
        ]
    readings: list[tuple[Decimal, Decimal]] = []
    for digits in wholes:
        if len(digits) + len(fraction) > _MAX_DIGITS:
            continue
        written = f"{digits}.{fraction}" if fraction else digits
        value = Decimal(written).scaleb(exponent) * sign
        readings += [(value, quantum) for quantum in _quanta(digits, fraction, exponent)]
    return tuple(dict.fromkeys(readings))


def _read(text: str, match: re.Match[str]) -> tuple[NumberReading, int] | None:
    """The number and how far its unit reaches."""
    sign = 1
    if match["late_sign"] or (
        match["sign"] == "-" and not _is_binary_minus(text, match.start("sign"))
    ):
        sign = -1
    start = match.start()
    if match["sign"] and sign == 1:
        start = match.start("sign") + 1
    while text[start] == " ":
        start += 1

    end = match.end()
    percent = bool(match["percent"])
    exact = False
    readings = _written_readings(match, sign)
    plain_integer = re.fullmatch(r"\d{1,49}", match["whole"] or "") is not None and not (
        match["fraction"] or match["exponent"] or match["times"] or percent
    )
    denominator = _DENOMINATOR.match(text, end) if plain_integer else None
    if denominator and Decimal(denominator[1]):
        readings = ((Decimal(int(match["whole"]) * sign) / Decimal(denominator[1]), Decimal(0)),)
        end, exact = denominator.end(), True
        percent = bool(denominator["percent"])
    if not readings:
        return None

    currency = bool(match["currency"])
    if percent:
        unit_text, unit, unknown, used = "%", parse_unit("%"), False, 0
    else:
        unit_text, unit, unknown, used = unit_after(text[end:], currency)
    number = NumberReading(
        readings=readings,
        raw=text[start:end].strip(),
        start=start,
        end=end,
        exact=exact,
        percent=percent,
        unit=unit,
        unit_text=unit_text,
        unit_unknown=unknown,
    )
    return number, end + used


def _numbers_in(text: str) -> tuple[NumberReading, ...]:
    numbers: list[NumberReading] = []
    position = 0
    with localcontext(prec=50):
        while match := _NUMBER.search(text, position):
            position = match.end()
            if read := _read(text, match):
                numbers.append(read[0])
                # Past the unit, so the "1" of "m s-1" is not a second number.
                position = max(position, read[1])
    return tuple(numbers)


def find_numbers(text: str) -> tuple[NumberReading, ...]:
    """Every number in the first ``MAX_TEXT_CHARS`` characters, in order."""
    return _numbers_in(prepare(text))


_CLAUSE_END = re.compile(
    r"[;\n]|\.\s|,\s(?!\s*[=≈])|\((?=[^()\n]*[=≈])|\b(?:and|at|but|because|for|from|given|if|since|so|then|using|when|where|which|while|with)\b"
)


def _after_symbol(
    text: str, symbol: str, numbers: tuple[NumberReading, ...]
) -> NumberReading | None:
    parts = re.findall(r"[A-Za-z]+|\d+", symbol)
    if not parts:
        return None
    spelled = "_?".join(parts)
    heads = list(
        re.finditer(
            rf"(?<![A-Za-z0-9_]){spelled}(?:\^\(?\*\)?|\*)?\s*[=≈]", text, flags=re.IGNORECASE
        )
    )
    if not heads:
        return None
    start = heads[-1].end()
    stop = _CLAUSE_END.search(text, start)
    end = stop.start() if stop else len(text)
    start = max(start, text.rfind("=", start, end) + 1, text.rfind("≈", start, end) + 1)
    return next((n for n in numbers if start <= n.start < end), None)


def select_answer(
    text: str, symbol: str | None
) -> tuple[NumberReading | None, tuple[NumberReading, ...]]:
    """(the number to judge, every number). In order: after the last ``=``/``≈``
    of the clause starting at the last ``<symbol> =``; after the last ``=``/``≈``;
    the only number; the last number."""
    prepared = prepare(text)
    numbers = _numbers_in(prepared)
    if not numbers:
        return None, numbers
    if symbol and (chosen := _after_symbol(prepared, symbol, numbers)):
        return chosen, numbers
    equals = max(prepared.rfind("="), prepared.rfind("≈"))
    if equals >= 0 and (chosen := next((n for n in numbers if n.start > equals), None)):
        return chosen, numbers
    return numbers[-1], numbers
