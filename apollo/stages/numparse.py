"""Reading numbers out of a student's free text.

A fixed tokenizer over normalised text; student text is never evaluated. A
value is as written: scale words, currency and percent are in its ``unit``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, localcontext

from apollo.stages.units import (
    CURRENCY_DIMS,
    NO_DIMS,
    UNIT_CONNECTORS,
    Unit,
    is_unit_word,
    join_unit_words,
    parse_unit,
)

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
        "\u2010": "-",
        "\u2011": "-",
        **dict.fromkeys("×·⋅∙•‧", "*"),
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
# Only after a digit: elsewhere it is a second derivative.
_INCH_MARK = re.compile(r"(?<=\d)\ ?\u2033")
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
    plain = _INCH_MARK.sub(" inch", plain).replace("\x00", "").replace(r"\$", _ESCAPED_DOLLAR)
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
    # The message goes on after the unit, so the unit may not be all of it. A
    # plain currency ("$", "dollars") is open while any word follows.
    unit_open: bool = False


_NUMBER = re.compile(
    r"""
    (?P<sign>-|\+)?\ ?(?:(?P<currency>\$\ ?)(?P<late_sign>-)?)?
    # not glued to a name or a longer number, and not an exponent ("s^-1")
    (?<![A-Za-z_\d.^])(?<!\^-)(?<!\^\+)(?<!\^\()(?<!\^\(-)(?<!\^\(\+)
    (?:
        10\^\(?(?P<power>[-+]?\d{1,3})(?!\d)\)?
      | (?:
            # "0,697" is a decimal comma: nobody groups thousands after a lone 0.
            (?P<whole>(?!0[,\ ])\d{1,3}(?:[,\ ]\d{3})+(?!\d)|\d+)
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
    "ish lot bit few big tad a all am an and any are as at be but by can did do due eg for fee get go got had has he how "
    "i ie if in is it its me my net new no not now of off ok on one or our out per pm set so tax "
    "the then to too two up us use via vs was way we who why yes yet you".split()
)
_FOREIGN_UNIT_WORDS = frozenset(
    "feet foot pound pounds celsius fahrenheit ton tons tonne tonnes horsepower calorie calories "
    "furlong furlongs".split()
)
# A prefixed unit the table lacks: "gigapascals", "microseconds".
_PREFIXED_UNIT = re.compile(
    r"(?:tera|giga|mega|kilo|hecto|deca|deci|centi|milli|micro|nano|pico)"
    r"(?:met(?:er|re)|gram|second|pascal|newton|joule|watt|lit(?:er|re)|bar|calorie)s?"
)


def _is_foreign_unit(word: str) -> bool:
    """A unit by its spelling, though the table cannot read it."""
    lowered = word.lower()
    return lowered in _FOREIGN_UNIT_WORDS or (
        not is_unit_word(word) and bool(_PREFIXED_UNIT.fullmatch(lowered))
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


_RUN_PART = re.compile(
    r"(?P<mark>\ ?[.*/^_(\-÷⁄]{0,3}\ ?)(?:(?P<word>[A-Za-z$°]+)|(?P<digit>\d{1,2}(?!\d)))\)?"
)
_AFTER_CONNECTOR = re.compile(r"[\ -]*(?:(?:1|one)\ )?\(?([A-Za-z°]+)")
# Where a unit can stop: the end, punctuation, a bracket or an equals sign.
# A full stop or comma counts only when it is written against the unit: "m . s" goes on.
_UNIT_END = re.compile(r"[\ \"'*]*(?:$|[;!?\n()\[\]{}=≈])|[.,:](?![A-Za-z0-9])")


def _unit_like(word: str) -> bool:
    lowered = word.lower()
    return (
        is_unit_word(word)
        or _is_foreign_unit(word)
        or lowered in UNIT_CONNECTORS
        or (len(word) <= 3 and lowered not in _SHORT_WORDS)
        or any(
            lowered.startswith(head) and is_unit_word(lowered[len(head) :])
            for head in ("per", "square", "cubic")
        )
    )


def unit_stops(rest: str) -> bool:
    """Whether nothing after a unit could still belong to it."""
    return bool(_UNIT_END.match(rest))


def _more_unit(tail: str, position: int, read: bool) -> int:
    """Where the unit-like text starting at ``position`` stops (``position`` if none does).

    ``read`` says a unit was read up to here.
    """
    connected = False
    while match := _RUN_PART.match(tail, position):
        mark, word, digit = match["mark"].strip(), match["word"], match["digit"]
        glued = match["mark"] == mark
        if "." in mark and not (glued and mark == "."):
            break
        if digit:
            # An exponent ("m.s-1", "m s -1"), or the 1 of "every 1 second".
            exponent = (
                read
                and (
                    glued
                    or (
                        mark in ("-", "^")
                        and match["mark"].strip(" ") == mark
                        and not (match["mark"][0] == match["mark"][-1] == " ")
                    )
                )
                and not (not glued and re.match(r"\ ?[A-Za-z]", tail[match.end() :]))
            )
            if not (exponent or (connected and digit == "1")):
                break
        elif word.lower() in UNIT_CONNECTORS:
            following = _AFTER_CONNECTOR.match(tail, match.end())
            after_per = read and word.lower() == "per"
            if not following or not (
                _unit_like(following[1])
                or (after_per and following[1].lower() not in _SHORT_WORDS | {"unit", "units"})
            ):
                break
        elif word.lower() in ("squared", "cubed"):
            if not read:
                break
        elif word.lower() == "to":
            if not (read and re.match(r"\ the\b", tail[match.end() :])):
                break
        elif mark in (".", "-") or (not mark and glued):
            # Glued to the unit, a letter or a digit is part of it.
            if not (_unit_like(word) or (read and not mark)):
                break
        elif mark in ("", "("):
            if not (connected or (read and is_unit_word(word))):
                break
        elif not (read or _unit_like(word)):
            break
        connected = True
        position = match.end()
    return position


def unit_after(tail: str, currency: bool) -> tuple[str, Unit | None, bool, int]:
    """(unit text, unit, unknown, characters used) for the text after a number."""
    # Only the start of the tail can be a unit, and the whole tail can be long.
    written, tail = tail, join_unit_words(tail[:200]) + tail[200:]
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
            or _is_foreign_unit(first)
            or (len(first) <= 3 and lowered not in _SHORT_WORDS)
        ):
            unknown = first

    start = tokens[0][1] if unknown else used
    end = _more_unit(tail, start, bool(unknown) or (found is not None and used > 0))
    if end > start:
        # Half a unit is no unit, and none of its digits is another number.
        return written[:end].strip(), None, True, end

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
    rest = text[end + used :]
    if unit is not None and unit.dims == CURRENCY_DIMS and unit.scale == 1:
        # The sign or word does not say the size, so any later word may.
        unit_open = any(character.isalpha() for character in rest)
    else:
        unit_open = used > 0 and not unit_stops(rest)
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
        unit_open=unit_open,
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


def spelled(symbol: str) -> str:
    """The pattern for ``symbol`` as it is typed: ``v_2`` and ``v2`` are the same.
    Empty when the symbol has no letter or digit."""
    return "_?".join(re.findall(r"[A-Za-z]+|\d+", symbol))


def _after_symbol(
    text: str, symbol: str, numbers: tuple[NumberReading, ...]
) -> tuple[NumberReading, ...]:
    """The numbers after the last ``=`` of the clause starting at ``<symbol> =``."""
    name = spelled(symbol)
    if not name:
        return ()
    heads = list(
        re.finditer(rf"(?<![A-Za-z0-9_]){name}(?:\^\(?\*\)?|\*)?\s*[=≈]", text, flags=re.IGNORECASE)
    )
    if not heads:
        return ()
    start = heads[-1].end()
    stop = _CLAUSE_END.search(text, start)
    end = stop.start() if stop else len(text)
    start = max(start, text.rfind("=", start, end) + 1, text.rfind("≈", start, end) + 1)
    return tuple(n for n in numbers if start <= n.start < end)


# "v1 =", "h =": the equals sign belongs to something with a name.
_NAMED = re.compile(r"[A-Za-z][A-Za-z0-9_]*(?:\^\*|\*)?\s*$")


def select_answer(
    text: str, symbol: str | None
) -> tuple[NumberReading | None, tuple[NumberReading, ...]]:
    """(the number to judge, every number). In order: after the last ``=``/``≈``
    of the clause starting at the last ``<symbol> =``; after the last ``=``/``≈``;
    the only number; the last number."""
    chosen, numbers, _ = select_with_certainty(text, symbol)
    return chosen, numbers


def select_with_certainty(
    text: str, symbol: str | None
) -> tuple[NumberReading | None, tuple[NumberReading, ...], bool]:
    """``select_answer``, and whether the choice is more than a guess."""
    prepared = prepare(text)
    numbers = _numbers_in(prepared)
    if not numbers:
        return None, numbers, False
    only = len(numbers) == 1
    if symbol and (clause := _after_symbol(prepared, symbol, numbers)):
        return clause[0], numbers, only or len(clause) == 1
    equals = max(prepared.rfind("="), prepared.rfind("≈"))
    if equals >= 0 and (chosen := next((n for n in numbers if n.start > equals), None)):
        unnamed = not _NAMED.search(prepared[:equals])
        return chosen, numbers, only or (chosen is numbers[-1] and unnamed)
    return numbers[-1], numbers, only
