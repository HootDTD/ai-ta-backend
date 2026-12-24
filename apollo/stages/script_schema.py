"""The step script: what a model writes, what code stores, and the facts it is checked against.

A draft has no field for anything code owns, so a model cannot state an expected
value, a tolerance or the script's kind. Stored numbers are decimal strings.
"""

from __future__ import annotations

import copy
import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from apollo.persistence.models import Problem
from apollo.stages.rounding import CARRY_SIG_FIGS

_Name = Annotated[str, Field(min_length=1, max_length=40)]
_Unit = Annotated[str, Field(min_length=1, max_length=40)] | None
_Number = Annotated[str, Field(min_length=1, max_length=60)]
_Line = Annotated[str, Field(min_length=1, max_length=200)]
_Sentence = Annotated[str, Field(min_length=1, max_length=400)]
_Paragraph = Annotated[str, Field(min_length=1, max_length=800)]
_Note = Annotated[str, Field(max_length=400)]
_Finite = Annotated[float, Field(allow_inf_nan=False)]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Constant(_Model):
    symbol: _Name
    latex: _Name
    value: _Number
    unit: _Unit
    note: _Note


class Answer(_Model):
    symbol: _Name | None
    unit: _Unit


class Formula(_Model):
    name: _Line
    aliases: Annotated[list[_Line], Field(max_length=8)]


class InputSource(_Model):
    kind: Literal["given", "constant", "step", "material"]
    doc_id: int | None
    locator: _Line | None
    note: _Note


class ScriptInput(_Model):
    symbol: _Name
    latex: _Name
    unit: _Unit
    source: InputSource
    value: _Number | None  # honoured only for material; code fills the others


class Hints(_Model):
    nudge: _Sentence


class NumericCheck(_Model):
    type: Literal["numeric"]
    symbol: _Name
    latex: _Name
    expression: _Sentence
    unit: _Unit
    value_kind: Literal["real", "integer"]
    bound: Annotated[list[_Name], Field(max_length=4)]
    claimed_value: _Number


class Verify(_Model):
    kind: Literal["derivative_equals", "equals"]
    of: _Sentence


class SymbolicCheck(_Model):
    type: Literal["symbolic"]
    symbol: _Name
    latex: _Name
    variable: _Name
    expression: _Sentence
    verify: Verify
    up_to_constant: bool
    domain: Annotated[list[_Finite], Field(min_length=2, max_length=2)]

    @field_validator("domain")
    @classmethod
    def _ascending(cls, domain: list[float]) -> list[float]:
        if not domain[0] < domain[1]:
            raise ValueError("domain must be [low, high] with low < high")
        return domain


class AcceptPart(_Model):
    id: _Name
    text: _Sentence


class IdeaCheck(_Model):
    type: Literal["idea"]
    expected_text: _Paragraph
    accept: Annotated[list[AcceptPart], Field(min_length=1, max_length=6)]

    @field_validator("accept")
    @classmethod
    def _unique_ids(cls, parts: list[AcceptPart]) -> list[AcceptPart]:
        if len({part.id for part in parts}) != len(parts):
            raise ValueError("accept ids must be unique")
        return parts


class _StepText(_Model):
    covers: Annotated[list[_Line], Field(max_length=40)]
    name: _Line
    instruction: _Paragraph
    why: _Sentence
    usual_mistake: _Sentence
    hints: Hints
    retrieval_query: _Line


Check = Annotated[NumericCheck | SymbolicCheck | IdeaCheck, Field(discriminator="type")]


class ScriptStep(_StepText):
    formula: Formula
    inputs: Annotated[list[ScriptInput], Field(max_length=16)]
    checks: Annotated[list[Check], Field(min_length=1, max_length=8)]


class _ScriptText(_Model):
    route: Annotated[str, Field(min_length=1, max_length=600)]
    constants: Annotated[list[Constant], Field(max_length=12)]
    answer: Answer


class ScriptDraft(_ScriptText):
    steps: Annotated[list[ScriptStep], Field(min_length=1, max_length=12)]


class StoredInput(ScriptInput):
    value: _Number
    verified: bool


class StoredFormula(Formula):
    display: str


class Diagnostic(_Model):
    category: Literal["sign", "units", "wrong_input", "wrong_formula", "rounding", "other_step"]
    part: str
    value: str


class StoredNumericCheck(NumericCheck):
    expected_value: str
    expected_exact: str
    tol_abs: str
    worked_line: str
    diagnostics: list[Diagnostic]
    leak_check: Literal["strict", "weak"]


class Sample(_Model):
    x: str
    value: str


class StoredSymbolicCheck(SymbolicCheck):
    samples: list[Sample]
    worked_line: str


class StoredIdeaCheck(IdeaCheck):
    """An idea check is stored as written."""


StoredCheck = Annotated[
    StoredNumericCheck | StoredSymbolicCheck | StoredIdeaCheck, Field(discriminator="type")
]


class StoredStep(_StepText):
    formula: StoredFormula
    inputs: Annotated[list[StoredInput], Field(max_length=16)]
    checks: Annotated[list[StoredCheck], Field(min_length=1, max_length=8)]


class ResidualSummary(_Model):
    checked: int
    not_checkable: int


class ChecksSummary(_Model):
    residual: ResidualSummary


class StoredScript(_ScriptText):
    version: Literal[1] = 1
    carry_sig_figs: int = CARRY_SIG_FIGS
    kind: Literal["numeric", "symbolic", "conceptual"]
    checks_summary: ChecksSummary
    steps: Annotated[list[StoredStep], Field(min_length=1, max_length=12)]


def derived_names(step: ScriptStep | StoredStep, check_index: int) -> frozenset[str]:
    """The values the student had to work out before the check at ``check_index``.

    Tolerance, diagnostics and the carried-slip rule all mean this set.
    """
    from_steps = {item.symbol for item in step.inputs if item.source.kind == "step"}
    earlier = {
        check.symbol for check in step.checks[:check_index] if not isinstance(check, IdeaCheck)
    }
    return frozenset(from_steps | earlier)


def evaluation_inputs(step: StoredStep, check_index: int) -> dict[str, Decimal]:
    """The values the check at ``check_index`` is evaluated with."""
    values = {item.symbol: Decimal(item.value) for item in step.inputs}
    for check in step.checks[:check_index]:
        if isinstance(check, StoredNumericCheck):
            values[check.symbol] = Decimal(check.expected_value)
    return values


@dataclass(frozen=True)
class ProblemFacts:
    """A problem as plain data: a rollback expires ORM rows, so nothing holds one."""

    problem_text: str
    given_values: dict[str, float]
    target_unknown: str
    steps: tuple[dict[str, Any], ...]

    @classmethod
    def from_row(cls, problem: Problem) -> ProblemFacts:
        document: dict[str, Any] = dict(problem.reference_solution or {})
        return cls(
            problem_text=str(problem.problem_text),
            given_values=dict(problem.given_values or {}),
            target_unknown=str(problem.target_unknown or ""),
            steps=tuple(copy.deepcopy(document.get("steps") or [])),
        )

    @classmethod
    def from_payload(cls, payload: dict[str, Any]) -> ProblemFacts:
        """A public problem payload that has no row yet, split exactly as insert would."""
        return cls.from_row(Problem.from_pydantic_payload(payload, course_id=0, concept_id=0))


# Keywords OpenAI strict mode rejects or that only pydantic needs to enforce.
_DROPPED = frozenset(
    {
        "default",
        "title",
        "discriminator",
        "minLength",
        "maxLength",
        "pattern",
        "minItems",
        "maxItems",
    }
)


def strict_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """``model``'s JSON schema in the form an OpenAI strict ``response_format`` accepts."""
    return _strict(model.model_json_schema())


def _strict(node: Mapping[str, Any]) -> dict[str, Any]:
    out = {key: value for key, value in node.items() if key not in _DROPPED}
    if "oneOf" in out:
        out["anyOf"] = out.pop("oneOf")
    if "const" in out:
        out["enum"] = [out.pop("const")]
    if "anyOf" in out:
        out["anyOf"] = [_strict(branch) for branch in out["anyOf"]]
    if "items" in out:
        out["items"] = _strict(out["items"])
    # The keys of these two are names, so a field called "title" survives.
    for key in ("properties", "$defs"):
        if key in out:
            out[key] = {name: _strict(sub) for name, sub in out[key].items()}
    if "properties" in out:
        out["additionalProperties"] = False
        out["required"] = list(out["properties"])
    return out


SCRIPT_DRAFT_SCHEMA: dict[str, Any] = strict_json_schema(ScriptDraft)


def document_sha(document: Mapping[str, Any]) -> str:
    """sha256 of a stored ``script`` column value in canonical JSON."""
    canonical = json.dumps(document, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode()).hexdigest()


def script_sha(script: StoredScript) -> str:
    """The sha of a usable script; an attempt pins the one it started with."""
    return document_sha(script.model_dump(mode="json"))
