"""The path the turn modules use, from a model reply to a verdict on a student's number."""

from __future__ import annotations

from apollo.stages.numeric_verdict import judge_numeric
from apollo.stages.script_schema import (
    ProblemFacts,
    StoredNumericCheck,
    StoredScript,
    evaluation_inputs,
)
from apollo.stages.script_store import save_script
from apollo.stages.script_writer import write_script
from apollo.stages.scripts import load_usable_script, solution_fingerprint
from apollo.stages.tests.test_script_store import _add, _Factory, _problem, factory
from apollo.stages.tests.test_script_writer import _GOOD, _Client, _reply

__all__ = ["factory"]  # the SQLite script tables, reused as a fixture


async def test_written_script_judges_a_student_answer(factory: _Factory) -> None:
    await _add(factory, _problem(1))
    async with factory() as db:
        problem = _problem(1)
        written = write_script(ProblemFacts.from_row(problem), (), client=_Client(_reply(_GOOD)))
        await save_script(
            db,
            problem_id=1,
            course_id=1,
            fingerprint=solution_fingerprint(problem),
            written=written,
        )
        await db.commit()

    async with factory() as db:
        row = await load_usable_script(db, _problem(1))
    assert row is not None
    script = StoredScript.model_validate(row.script)

    step, index, check = next(
        (step, index, check)
        for step in script.steps
        for index, check in enumerate(step.checks)
        if isinstance(check, StoredNumericCheck) and check.symbol == script.answer.symbol
    )
    inputs = evaluation_inputs(step, index)

    assert judge_numeric("194 kPa", check, inputs=inputs).is_accepted
    assert judge_numeric("206000 Pa", check, inputs=inputs).is_miss
