"""The wrong-number note of a graded report (rule 18): words owned by code, no credit.

The note never holds an expected value, a formula or a diagnostic.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from typing import Any, cast

from sqlalchemy import CursorResult, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from apollo.persistence.models import Problem, ProblemAttempt
from apollo.persistence.stage_models import StageAttempt
from apollo.stages.model import EXAM, TEACH_APOLLO
from apollo.stages.number_reader import (
    PURPOSE,
    Stated,
    StatedValues,
    read_stated_values,
    split_final,
)
from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.script_schema import StoredNumericCheck, StoredScript
from apollo.stages.scripts import load_usable_script
from config import models
from config.settings import apollo_stages_tables_ready

logger = logging.getLogger(__name__)

NOTE_KEY = "number_note"


async def with_number_note(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    stage: int,
    attempt_id: int | None,
    problem_id: int | None,
) -> dict[str, Any]:
    """A Done payload with its note, or the same object. Never raises an ``Exception``.

    The model is asked only on a first grade, which the grading claim gives to
    one request per attempt; a replay serves what that request stored.
    """
    try:
        if not apollo_stages_tables_ready() or attempt_id is None or problem_id is None:
            return payload
        if not payload.get("already_graded"):
            # The spec changes the Teach Apollo report only for a grade made on
            # reasoning, which Done says here; the Exam report is new.
            provenance = payload.get("grading_provenance") or {}
            if stage == TEACH_APOLLO and "reasoning_rule" not in provenance:
                return payload
            note = await _new_note(
                db, payload, stage=stage, attempt_id=attempt_id, problem_id=problem_id
            )
        elif stage == EXAM:
            return payload  # its stored report, note included, is already merged in
        else:
            note = await _stored_note(db, attempt_id=attempt_id)
        return {**payload, NOTE_KEY: note} if note else payload
    except Exception as exc:  # noqa: BLE001 - the grade is committed; its response must not change
        # The class name only: a validation or model error can quote student text.
        logger.warning(
            "apollo_number_note_failed stage=%s attempt_id=%s error=%s",
            stage,
            attempt_id,
            type(exc).__name__,
        )
        return payload


async def _stored_note(db: AsyncSession, *, attempt_id: int) -> str | None:
    async with db.begin_nested():
        report = await db.scalar(
            select(ProblemAttempt.diagnostic_report).where(ProblemAttempt.id == attempt_id)
        )
    return report.get(NOTE_KEY) if isinstance(report, dict) else None


async def _new_note(
    db: AsyncSession,
    payload: dict[str, Any],
    *,
    stage: int,
    attempt_id: int,
    problem_id: int,
) -> str | None:
    """Read what the student stated, build the note and store it."""
    # A cycle at module level: exam.message leads to exam.submit, which imports this.
    from apollo.stages.exam.message import MAX_ATTEMPT_CHARS  # noqa: PLC0415

    texts = [m["content"] for m in payload.get("transcript") or [] if m["role"] == "student"]
    if not texts or sum(map(len, texts)) > MAX_ATTEMPT_CHARS:
        return None
    # A savepoint, so that a failed statement does not abort the caller's session.
    async with db.begin_nested():
        problem = await db.get(Problem, problem_id)
        row = await load_usable_script(db, problem) if problem is not None else None
        if problem is None or row is None or not row.script:
            return None
        problem_text = str(problem.problem_text)
        script = StoredScript.model_validate(row.script)
    if split_final(script) is None:
        return None
    # No connection is held in a transaction during the model call.
    await db.commit()
    # The client's own timeout is per network read, not in total.
    stated = await asyncio.wait_for(
        asyncio.to_thread(read_stated_values, script, problem_text=problem_text, messages=texts),
        timeout=models.STAGE_CALLS[PURPOSE][3],
    )
    note = build_note(script, stated, texts)
    if note:
        await _store(db, note, stage=stage, attempt_id=attempt_id)
    outcome = "noted" if note else "not_stated" if stated.final is None else "no_miss"
    logger.info("apollo_number_note stage=%s attempt_id=%s outcome=%s", stage, attempt_id, outcome)
    return note


async def _store(db: AsyncSession, note: str, *, stage: int, attempt_id: int) -> None:
    """Add the note to the attempt's stored report with a Core update of that column."""
    model: type[StageAttempt] | type[ProblemAttempt]
    column: Any
    key: Any
    if stage == EXAM:
        model, column, key = StageAttempt, StageAttempt.report, StageAttempt.attempt_id
    else:
        model, column, key = ProblemAttempt, ProblemAttempt.diagnostic_report, ProblemAttempt.id
    async with db.begin_nested():
        current = await db.scalar(select(column).where(key == attempt_id))
        result = await db.execute(
            update(model)
            .where(key == attempt_id)
            .values({column.key: {**(current or {}), NOTE_KEY: note}})
            .execution_options(synchronize_session=False)
        )
        # Row security hides a row as a silent 0.
        if cast("CursorResult[Any]", result).rowcount != 1:
            raise RuntimeError("number note not stored")
    await db.commit()


def build_note(script: StoredScript, stated: StatedValues, messages: Sequence[str]) -> str | None:
    """The note's text, or ``None`` when there is nothing to point out."""
    split = split_final(script)
    if split is None or stated.final is None:
        return None
    (final_step, final), others = split
    if not _misses(stated.final, final, messages):
        return None

    where = f'Look again at the step "{final_step}".'
    for step, check in others:
        written = stated.earlier.get(check.symbol)
        if written and _misses(written, check, messages):
            where = (
                f'The first value that does not match is at the step "{step}", '
                f"where you wrote {check.symbol} = {written.text}."
            )
            break
    return (
        f"Your final value, {final.symbol} = {stated.final.text}, is not right. "
        f"{where} This check did not change your grade."
    )


def _misses(stated: Stated, check: StoredNumericCheck, messages: Sequence[str]) -> bool:
    """Wrong or the wrong unit, with nothing the student wrote saying otherwise.

    ``inputs``, ``reported`` and ``later`` are not passed to the judge: a carried
    slip would count as correct, and another step's value as jumping ahead, and
    either would hide a wrong value in a finished report.
    """
    if not judge_numeric(stated.text, check).is_miss:
        return False
    # The copy may have lost a unit or a power of ten that the quote still holds:
    # "P2 = 28.1 psi" copied as a bare 28.1 would otherwise be called wrong.
    quoted = judge_numeric(stated.quote, check)
    if quoted.is_accepted or quoted.outcome in ("too_coarse", "unit_unknown"):
        return False
    # The model may have quoted a value the student later replaced, and an
    # accepted raw reading stands (the rule for modules B and C).
    # Only from the quote's last message on: a right value given before it was replaced.
    said = [" ".join(m.split()) for m in messages]
    first = next((i for i in range(len(said) - 1, -1, -1) if stated.quote in said[i]), 0)
    return not any(judge_numeric(m, check).is_accepted for m in messages[first:])
