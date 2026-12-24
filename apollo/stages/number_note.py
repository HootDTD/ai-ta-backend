"""The wrong-number note of a graded report (rule 18): words owned by code, no credit.

The note never holds an expected value, a formula or a diagnostic.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence

from apollo.stages.number_reader import Stated, StatedValues, split_final
from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.script_schema import StoredNumericCheck, StoredScript

logger = logging.getLogger(__name__)

NOTE_KEY = "number_note"


def build_note(script: StoredScript, stated: StatedValues, messages: Sequence[str]) -> str | None:
    """The note's text, or ``None`` when there is nothing to point out."""
    split = split_final(script)
    if split is None or stated.final is None:
        return None
    (final_step, final), others = split
    if not _misses(stated.final, final, [check for _, check in others], messages):
        return None

    where = f'Look again at the step "{final_step}".'
    for index, (step, check) in enumerate(others):
        written = stated.earlier.get(check.symbol)
        rest = [other for _, other in others[:index] + others[index + 1 :]] + [final]
        if written and _misses(written, check, rest, messages):
            where = (
                f'The first value that does not match is at the step "{step}", '
                f"where you wrote {check.symbol} = {written.text}."
            )
            break
    logger.info("number note made symbol=%s", final.symbol)
    return (
        f"Your final value, {final.symbol} = {stated.final.text}, is not right. "
        f"{where} This check did not change your grade."
    )


def _misses(
    stated: Stated,
    check: StoredNumericCheck,
    others: Sequence[StoredNumericCheck],
    messages: Sequence[str],
) -> bool:
    """Wrong or the wrong unit, with nothing the student wrote saying otherwise.

    ``inputs`` and ``reported`` are not passed to the judge: with them a carried
    slip counts as correct and would hide a wrong final value.
    """
    if not judge_numeric(stated.text, check, later=others).is_miss:
        return False
    # The copy may have lost a unit or a power of ten that the quote still holds:
    # "P2 = 28.1 psi" copied as a bare 28.1 would otherwise be called wrong.
    quoted = judge_numeric(stated.quote, check, later=others)
    if quoted.is_accepted or quoted.outcome in ("too_coarse", "unit_unknown"):
        return False
    # The model may have quoted a value the student later replaced, and an
    # accepted raw reading stands (the rule for modules B and C).
    return not any(judge_numeric(m, check, later=others).is_accepted for m in messages)
