"""The problem writer's reply, and the stored payload code makes of it.

A draft has no step numbers and no procedure order: code counts them from the
written order. It has no free-key maps, which strict mode cannot express.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from apollo.ontology.nodes import (
    ConditionContent,
    DefinitionContent,
    ProcedureStepContent,
    SimplificationContent,
    VariableMappingContent,
)
from apollo.schemas.problem import Difficulty
from apollo.stages.script_schema import ScriptDraft, strict_json_schema

_Name = Annotated[str, Field(min_length=1)]
_FORBID = ConfigDict(extra="forbid")


class _Model(BaseModel):
    model_config = _FORBID


class GivenValue(_Model):
    symbol: _Name
    value: Annotated[float, Field(allow_inf_nan=False)]


class Substitution(_Model):
    symbol: _Name
    equals: _Name


class EquationBody(_Model):
    symbolic: _Name
    label: str
    display: bool


class ConditionBody(ConditionContent):
    model_config = _FORBID


class SimplificationBody(SimplificationContent):
    model_config = _FORBID

    substitution: list[Substitution]


class DefinitionBody(DefinitionContent):
    model_config = _FORBID


class MappingBody(VariableMappingContent):
    model_config = _FORBID


class ProcedureBody(ProcedureStepContent):
    model_config = _FORBID

    uses_equations: list[_Name]


class _Step(_Model):
    id: _Name
    depends_on: list[_Name]


class EquationStep(_Step):
    entry_type: Literal["equation"]
    content: EquationBody


class ConditionStep(_Step):
    entry_type: Literal["condition"]
    content: ConditionBody


class SimplificationStep(_Step):
    entry_type: Literal["simplification"]
    content: SimplificationBody


class DefinitionStep(_Step):
    entry_type: Literal["definition"]
    content: DefinitionBody


class MappingStep(_Step):
    entry_type: Literal["variable_mapping"]
    content: MappingBody


class ProcedureStep(_Step):
    entry_type: Literal["procedure_step"]
    content: ProcedureBody


DraftStep = Annotated[
    EquationStep
    | ConditionStep
    | SimplificationStep
    | DefinitionStep
    | MappingStep
    | ProcedureStep,
    Field(discriminator="entry_type"),
]


class ProblemDraft(_Model):
    problem_text: _Name
    given_values: list[GivenValue]
    target_unknown: str
    bound_variables: list[_Name]
    reference_solution: Annotated[list[DraftStep], Field(min_length=1)]
    script: ScriptDraft

    @field_validator("given_values")
    @classmethod
    def _unique_givens(cls, givens: list[GivenValue]) -> list[GivenValue]:
        if len({given.symbol for given in givens}) != len(givens):
            raise ValueError("given symbols must be unique")
        return givens

    @field_validator("reference_solution")
    @classmethod
    def _unique_step_ids(cls, steps: list[DraftStep]) -> list[DraftStep]:
        if len({step.id for step in steps}) != len(steps):
            raise ValueError("step ids must be unique")
        return steps


PROBLEM_DRAFT_SCHEMA: dict[str, Any] = strict_json_schema(ProblemDraft)


def to_payload(
    draft: ProblemDraft, *, code: str, concept_slug: str, difficulty: Difficulty
) -> dict[str, Any]:
    """The public problem payload. The step script is stored apart, so it is not in it."""
    steps: list[dict[str, Any]] = []
    order = 0
    for number, step in enumerate(draft.reference_solution, 1):
        content = step.content.model_dump()
        if isinstance(step, SimplificationStep):
            content["substitution"] = {
                pair.symbol: pair.equals for pair in step.content.substitution
            }
        elif isinstance(step, ProcedureStep):
            order += 1
            content["order"] = order
        steps.append(
            {
                "step": number,
                "entry_type": step.entry_type,
                "id": step.id,
                "content": content,
                "depends_on": list(step.depends_on),
            }
        )
    return {
        "id": code,
        "concept_id": concept_slug,
        "difficulty": difficulty,
        "problem_text": draft.problem_text,
        "given_values": {given.symbol: given.value for given in draft.given_values},
        "target_unknown": draft.target_unknown,
        "bound_variables": list(draft.bound_variables),
        "reference_solution": steps,
    }
