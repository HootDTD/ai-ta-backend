"""Rule 10: a result that differs from the expected value only by rounding is accepted."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, localcontext

# An earlier result may have been carried with this many significant figures.
CARRY_SIG_FIGS = 3

_PRECISION = 50
_EXACT_ALLOWANCE = Decimal("1e-9")
_EXACT_SIG_FIGS = 99


def accept(expected: Decimal, written: Decimal, quantum: Decimal, tol: Decimal) -> bool:
    """Whether ``written`` is ``expected``, rounded or truncated at its own precision.

    ``quantum`` is the place value of the last written digit, 0 for an exact
    fraction or closed form. ``tol`` is how far rounding earlier results can
    move the result. The script writer's claimed value, the cold solve and the
    student are all judged here.
    """
    with localcontext(prec=_PRECISION):
        if quantum == 0:
            return abs(written - expected) <= tol + _EXACT_ALLOWANCE * abs(expected)
        # Positive when the written value is the larger in magnitude.
        excess = written - expected if expected >= 0 else expected - written
        return -(tol + quantum) < excess <= tol + quantum / 2


def _digits(value: Decimal) -> int:
    with localcontext(prec=_PRECISION):
        return len(value.normalize().as_tuple().digits)


def needed_sig_figs(x: Decimal, cap: int = 6) -> int:
    """Significant figures it takes to write ``x`` exactly, at most ``cap``."""
    return min(_digits(x), cap)


def written_sig_figs(value: Decimal, quantum: Decimal) -> int:
    """Significant figures of a written number; an exact one has more than any."""
    if quantum == 0:
        return _EXACT_SIG_FIGS
    if value == 0:
        return 1
    return max(1, value.adjusted() - quantum.adjusted() + 1)


def half_unit(x: Decimal, sig: int) -> Decimal:
    """Half a unit in the ``sig``-th figure of ``x``; 0 when ``sig`` figures hold it exactly."""
    if _digits(x) <= sig:
        return Decimal(0)
    return Decimal(5).scaleb(x.adjusted() - sig)


def is_too_coarse(expected: Decimal, written: Decimal, quantum: Decimal) -> bool:
    """Whether a value ``accept`` takes was written with too few figures to credit."""
    # A converted expected value carries a division's residue: 71.999... for 72.
    with localcontext(prec=_PRECISION):
        if abs(written - expected) <= _EXACT_ALLOWANCE * abs(expected):
            return False
    needed = needed_sig_figs(expected)
    if written_sig_figs(written, quantum) < min(CARRY_SIG_FIGS, needed):
        return True
    # A short value leaves no room to round: "1" would otherwise pass for 0.5.
    if needed > CARRY_SIG_FIGS:
        return False
    with localcontext(prec=_PRECISION):
        last_place = Decimal(1).scaleb(int(expected.normalize().as_tuple().exponent))
    return quantum > last_place


def format_value(x: Decimal, sig: int = 6) -> str:
    """``x`` to ``sig`` significant figures, as Hoot writes it."""
    with localcontext(prec=sig, rounding=ROUND_HALF_UP):
        rounded = (+x).normalize()
    if rounded == 0:
        return "0"
    if -7 <= rounded.adjusted() < 15:
        return f"{rounded:f}"
    return str(rounded)
