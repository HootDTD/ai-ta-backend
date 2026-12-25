"""Rule 6 for sources (contracts 6.8): none names a formula before it may be said."""

from __future__ import annotations

import asyncio
import dataclasses
from typing import Any

import pytest

from apollo.stages.model import COACHED, GUIDED, WALKTHROUGH
from apollo.stages.practice import citations
from apollo.stages.practice.state import PracticeState, StepSources
from apollo.stages.practice.tests import _builders, test_citations
from config.contracts import BundleSnippet

retrieved = test_citations.retrieved


class _Db(test_citations._Db):
    """The stored chunk ids are re-read; ``pack_context`` is patched to give them back."""

    async def execute(self, statement: object) -> Any:
        return type("Rows", (), {"all": staticmethod(list)})()


def _named() -> list[BundleSnippet]:
    plain = test_citations._GOOD
    base = test_citations._snippet
    return [
        plain,
        dataclasses.replace(base(12, "Speed rises."), doc_title="The continuity equation"),
        dataclasses.replace(base(13, "Speed rises."), section_path="4.1 Conservation of mass"),
        base(14, "Mass conservation links the two areas."),
    ]


def _state(stage: int, *, revealed: bool, chunk_ids: list[int]) -> PracticeState:
    state = _builders.opened(_builders.fluid(), stage=stage).state
    first = state.steps[0].model_copy(
        update={
            "formula_revealed": revealed,
            "sources": StepSources(chunk_ids=chunk_ids),
        }
    )
    return state.model_copy(update={"steps": [first, *state.steps[1:]]})


@pytest.mark.parametrize("stage", [GUIDED, COACHED])
def test_source_naming_the_formula_is_hidden_until_it_is_revealed_then_returns(
    retrieved: list[BundleSnippet], monkeypatch: pytest.MonkeyPatch, stage: int
) -> None:
    named = _named()
    retrieved.extend(named)
    monkeypatch.setattr(citations, "pack_context", lambda chunks, **_: list(named))
    context = dataclasses.replace(test_citations._CONTEXT, stage=stage)

    def find(state: PracticeState) -> StepSources:
        return asyncio.run(
            citations.find_step_sources(
                _Db(),  # type: ignore[arg-type]
                context=context,
                script=_builders.fluid(),
                step_index=0,
                state=state,
            )
        )

    def shown(at: int, *, revealed: bool) -> list[str]:
        bundle = asyncio.run(
            citations.reload_step_sources(
                _Db(),  # type: ignore[arg-type]
                context=dataclasses.replace(context, stage=at),
                script=_builders.fluid(),
                step_index=0,
                state=_state(at, revealed=revealed, chunk_ids=ids),
            )
        )
        return [snippet.id for snippet in bundle.snippets]

    # Every id is kept, so a source can come back later.
    ids = find(_builders.opened(_builders.fluid(), stage=stage).state).chunk_ids
    assert ids == [11, 12, 13, 14]
    assert shown(stage, revealed=False) == ["11"]
    assert shown(stage, revealed=True) == ["11", "12", "13", "14"]
    assert shown(WALKTHROUGH, revealed=False) == ["11", "12", "13", "14"]
