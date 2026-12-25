"""Rule 11: only sources that survived the filters are offered or shown as chips."""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest

from apollo.stages.guards import StageContext
from apollo.stages.practice import citations
from apollo.stages.practice.state import PracticeState, StepSources
from apollo.stages.practice.tests import _builders, _lookup
from apollo.stages.script_schema import InputSource, StoredInput
from config.contracts import BundleSnippet

_CONTEXT = StageContext(
    stage=1,
    attempt_id=1,
    problem_id=7,
    attempt_result=None,
    session_status="active",
    problem_withdrawn=False,
    practised_elsewhere=False,
    course_id=3,
    concept_id=1,
    difficulty="intro",
)
_OWN_DOCUMENT = 90
_SOLUTION_DOCUMENT = 91
_PRESSURE_STEP = 2


class _Db:
    """What the lookup reads from the session, beside the patched queries."""

    def __init__(self) -> None:
        self.rollbacks = 0

    async def get(self, model: object, ident: int) -> SimpleNamespace:
        facts = _builders.fluid_facts()
        return SimpleNamespace(
            problem_text=facts.problem_text,
            given_values=facts.given_values,
            target_unknown=facts.target_unknown,
            reference_solution={},
            provenance={"document_id": _OWN_DOCUMENT},
        )

    async def rollback(self) -> None:
        self.rollbacks += 1


def _snippet(chunk_id: int, text: str, *, document_id: int = 1, **meta: Any) -> BundleSnippet:
    return BundleSnippet(
        id=str(chunk_id),
        type="body",
        page=chunk_id,
        section_path="",
        text=text,
        figure_id=None,
        why="hit",
        source_path="",
        doc_title="Fluid notes",
        doc_short="Fluid notes",
        citation_marker=f"[Fluid notes, p. {chunk_id}]",
        metadata={"document_id": document_id, **meta},
    )


_GOOD = _snippet(11, "A narrowing pipe speeds the water up, so pressure falls along a streamline.")


def _leaky() -> list[BundleSnippet]:
    return [
        _snippet(12, "Speed rises in a throat.", document_id=_SOLUTION_DOCUMENT),
        _snippet(13, "Speed rises in a throat.", document_id=_OWN_DOCUMENT),
        _snippet(14, "Speed rises in a throat.", material_kind="solution"),
        _snippet(15, "so the outlet pressure comes to 194 kPa."),
        _snippet(16, f"Worked example. {_builders.fluid_facts().problem_text}"),
    ]


@pytest.fixture
def retrieved(monkeypatch: pytest.MonkeyPatch) -> list[BundleSnippet]:
    """What retrieval returns; fill it before looking a step up."""
    found: list[BundleSnippet] = []

    async def retrieve(**kwargs: Any) -> tuple[list[BundleSnippet], dict[str, Any]]:
        assert kwargs["search_space_id"] == _CONTEXT.course_id
        assert (kwargs["top_k"], kwargs["token_budget"]) == (4, 1200)
        return list(found), {}

    async def excluded(db: object, **kwargs: Any) -> set[int]:
        return {_SOLUTION_DOCUMENT}

    monkeypatch.setattr(citations, "read_only_session", _lookup.open_lookup_session)
    monkeypatch.setattr(citations, "retrieve_for_question", retrieve)
    monkeypatch.setattr(citations, "_excluded_document_ids", excluded)
    return found


def _state() -> PracticeState:
    return _builders.opened(_builders.fluid()).state


def _find(db: _Db, state: PracticeState | None = None, step: int = 0) -> StepSources:
    return asyncio.run(
        citations.find_step_sources(
            db,  # type: ignore[arg-type]
            context=_CONTEXT,
            script=_builders.fluid(),
            step_index=step,
            state=state or _state(),
        )
    )


def _chips(reply: str, cited: Sequence[str], snippets: Sequence[BundleSnippet]) -> list[str]:
    _, chips = citations.render_sources(reply, cited, citations.SourceBundle(tuple(snippets)))
    return [chip["label"] for chip in chips]


def test_citations_subset_of_survivors(retrieved: list[BundleSnippet]) -> None:
    retrieved.extend([*_leaky(), _GOOD])

    sources = _find(_Db())

    assert sources == StepSources(chunk_ids=[11], markers=["[Fluid notes, p. 11]"])
    # Chips come only from the ids offered and cited.
    assert _chips("[S1] [S7]", ["S1", "S7"], [_GOOD]) == ["[Fluid notes, p. 11]"]
    assert _chips("[S1]", [], [_GOOD]) == []


def test_the_final_answer_stays_withheld_after_its_step_is_closed(
    retrieved: list[BundleSnippet],
) -> None:
    retrieved.append(_snippet(15, "so the outlet pressure comes to 194 kPa."))
    closed = _state().model_copy(update={"done_steps": [0, 2], "current": 1})

    assert _find(_Db(), closed, step=1) == StepSources()


def test_seeded_worked_example_chunk_never_in_payload_or_chip(
    retrieved: list[BundleSnippet],
) -> None:
    worked = _builders.fluid().steps[_PRESSURE_STEP].checks[0].worked_line  # type: ignore[union-attr]
    example = f"Example 4.2. {_builders.fluid_facts().problem_text} Solution: {worked}"
    retrieved.extend([_snippet(20, example), _GOOD])

    sources = _find(_Db())
    survivors = [snippet for snippet in retrieved if int(snippet.id) in sources.chunk_ids]
    content, chips = citations.render_sources(
        "See [S1] and [S2].", ["S1", "S2"], citations.SourceBundle(tuple(survivors))
    )

    assert sources.chunk_ids == [11]
    assert content == "See [Fluid notes, p. 11] and."
    assert "Example 4.2" not in str(chips)


@pytest.mark.parametrize("broken", ["retrieve_for_question", "_excluded_document_ids"])
def test_retrieval_failure_gives_no_sources_and_no_error(
    retrieved: list[BundleSnippet], monkeypatch: pytest.MonkeyPatch, broken: str
) -> None:
    async def fail(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database gone")

    monkeypatch.setattr(citations, broken, fail)
    db = _Db()

    assert _find(db) == StepSources()
    # The failure was the lookup session's: the turn's transaction is left alone.
    assert db.rollbacks == 0


def test_a_slow_retrieval_is_given_up(
    retrieved: list[BundleSnippet], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def slow(**kwargs: Any) -> None:
        await asyncio.sleep(5)

    monkeypatch.setattr(citations, "retrieve_for_question", slow)
    monkeypatch.setattr(citations, "_LOOKUP_TIMEOUT_S", 0.01)
    db = _Db()

    assert _find(db) == StepSources()
    assert db.rollbacks == 0


def test_a_step_with_no_stored_source_is_reloaded_without_a_query() -> None:
    bundle = asyncio.run(
        citations.reload_step_sources(
            None,  # type: ignore[arg-type]
            context=_CONTEXT,
            script=_builders.fluid(),
            step_index=0,
            state=_state(),
        )
    )

    assert bundle.snippets == ()


def test_stray_markers_are_stripped() -> None:
    reply = (
        "Use it [S1]. Also [Made up, p. 9], [Slides, Week 12, p. 2] [Notes, §3.1] and [S9].\n"
        "  - keep [Fluid notes, p. 11] on $[0, 1]$, then [S9, S1]."
    )

    content, chips = citations.render_sources(reply, ["S9"], citations.SourceBundle((_GOOD,)))

    assert content == (
        "Use it [Fluid notes, p. 11]. Also, and.\n"
        "  - keep [Fluid notes, p. 11] on $[0, 1]$, then [Fluid notes, p. 11]."
    )
    assert chips == []


def _input(kind: str, doc_id: int | None) -> StoredInput:
    return StoredInput(
        symbol="rho",
        latex="rho",
        unit="kg/m^3",
        source=InputSource(kind=kind, doc_id=doc_id, locator=None, note="Table 2, water row"),  # type: ignore[arg-type]
        value="1000",
        verified=False,
    )


def test_source_note_dropped_when_document_not_retrieved() -> None:
    note = "Table 2, water row"

    assert citations.source_note(_input("material", 1), [_GOOD]) == note
    assert citations.source_note(_input("material", 2), [_GOOD]) == citations.WITHHELD_NOTE
    assert citations.source_note(_input("material", None), []) == citations.WITHHELD_NOTE
    for kind in ("given", "constant", "step"):
        assert citations.source_note(_input(kind, None), []) == note


def test_a_failed_lookup_logs_the_class_and_place_only(
    retrieved: list[BundleSnippet],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def lookup_fails(**kwargs: Any) -> None:
        raise RuntimeError("zebra-marker I think it is about 4")

    monkeypatch.setattr(citations, "retrieve_for_question", lookup_fails)
    caplog.set_level(logging.DEBUG)

    assert _find(_Db()) == StepSources()

    assert "zebra-marker" not in caplog.text
    assert "error=RuntimeError kind=none" in caplog.text
    assert re.search(r"test_citations\.py:\d+ lookup_fails", caplog.text)
