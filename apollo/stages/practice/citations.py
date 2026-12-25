"""A step's course sources (contracts 6.8): look up, filter, re-gate and cite.

State keeps chunk ids and markers only; the text is re-read on every turn, so
week gating and the filters apply each time.
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, cast

from rapidfuzz import fuzz
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import defer

from apollo.agent.structured_llm import error_frames, error_label
from apollo.hoot_bridge.reference_answer import (
    _document_id_of,
    _excluded_document_ids,
    _filter_leaked_snippets,
    _structured_citations,
)
from apollo.overseer.grounding import is_solution_bearing
from apollo.persistence.models import Problem
from apollo.stages.guards import StageContext
from apollo.stages.practice.leak_checks import (
    SOURCE_ID,
    SOURCE_REFERENCE,
    LeakContext,
    leak_context,
    names_withheld,
    states_open_value,
)
from apollo.stages.practice.state import PracticeState, StepSources
from apollo.stages.script_schema import ProblemFacts, StoredInput, StoredScript
from citations.formatter import CITATION_MARKER_PATTERN
from config.contracts import BundleSnippet
from database.models import Document, DocumentChunk
from database.session import get_async_session
from retrieval.context_packer import pack_context
from retrieval.document_visibility import active_document_conditions, build_chunk_metadata
from retrieval.pipeline import retrieve_for_question

_LOG = logging.getLogger(__name__)

_TOP_K = 4
_TOKEN_BUDGET = 1200
_LOOKUP_TIMEOUT_S = 6.0
# rapidfuzz partial ratio (0-100) with the problem text above which a snippet is
# taken to be the problem itself, typically a worked example of it.
PROBLEM_OVERLAP_THRESHOLD = 80.0
WITHHELD_NOTE = "this value comes from the worked solution"

# A space before a marker goes with it when the marker is removed.
_MARKER_LIKE = re.compile(rf" ?({CITATION_MARKER_PATTERN}|\[[^\[\]]*Week \d+[^\[\]]*\])")
_REFERENCE = re.compile(rf" ?{SOURCE_REFERENCE.pattern}")


@dataclass(frozen=True)
class SourceBundle:
    """The snippets offered to the writer this turn."""

    snippets: tuple[BundleSnippet, ...] = ()

    def by_id(self) -> dict[str, BundleSnippet]:
        """The ids the writer cites them by: S1, S2, ..."""
        return {f"S{number}": snippet for number, snippet in enumerate(self.snippets, 1)}


@dataclass(frozen=True)
class _Filters:
    excluded: set[int]  # solution documents and the problem's own source
    leaks: LeakContext


@asynccontextmanager
async def _lookup_session() -> AsyncIterator[AsyncSession]:
    """A read-only owner session for source lookups: a student's session cannot read
    provisioning runs or uploads, which are teacher-only. It bypasses row security,
    so every query on it must filter by the attempt's course.
    """
    async with get_async_session() as lookup:
        await lookup.execute(text("SET TRANSACTION READ ONLY"))
        yield lookup


async def _filters(
    db: AsyncSession,
    lookup: AsyncSession,
    context: StageContext,
    script: StoredScript,
    state: PracticeState,
) -> _Filters:
    problem_id = cast(int, context.problem_id)
    problem = await db.get(Problem, problem_id)
    if problem is None:
        raise LookupError(f"no problem {problem_id}")
    facts = ProblemFacts.from_row(problem)
    own_document = cast("dict[str, Any]", problem.provenance or {}).get("document_id")
    # No problem id: with one it reads the problem row without a course filter,
    # and the paired solution it then adds is already in the course-wide set.
    excluded = await _excluded_document_ids(
        lookup,
        course_id=context.course_id,
        problem=cast(Any, SimpleNamespace(database_id=None)),
    )
    if own_document is not None:
        excluded.add(int(own_document))
    leaks = leak_context(script, state, stage=context.stage, problem=facts, withhold_answer=True)
    return _Filters(excluded=excluded, leaks=leaks)


def _survivors(snippets: Sequence[BundleSnippet], filters: _Filters) -> list[BundleSnippet]:
    problem = " ".join(filters.leaks.problem_text.casefold().split())
    return [
        snippet
        for snippet in _filter_leaked_snippets(list(snippets), filters.excluded)
        if not is_solution_bearing({"metadata": snippet.metadata})
        and not states_open_value(snippet.text, filters.leaks)
        and fuzz.partial_ratio(problem, " ".join(snippet.text.casefold().split()))
        <= PROBLEM_OVERLAP_THRESHOLD
    ]


async def find_step_sources(
    db: AsyncSession,
    *,
    context: StageContext,
    script: StoredScript,
    step_index: int,
    state: PracticeState,
) -> StepSources:
    """Look the step's sources up once. A failure means no sources, never a failed turn."""
    try:
        async with _lookup_session() as lookup:
            filters = await _filters(db, lookup, context, script, state)
            snippets, _ = await asyncio.wait_for(
                retrieve_for_question(
                    query=script.steps[step_index].retrieval_query,
                    keywords=[],
                    search_space_id=context.course_id,
                    db_session=lookup,
                    top_k=_TOP_K,
                    token_budget=_TOKEN_BUDGET,
                ),
                _LOOKUP_TIMEOUT_S,
            )
        kept = _survivors(snippets, filters)
        sources = StepSources(
            chunk_ids=[int(snippet.id) for snippet in kept],
            markers=[snippet.citation_marker for snippet in kept],
        )
    except Exception as exc:
        _LOG.warning(
            "apollo_practice_sources_failed stage=lookup attempt=%s step=%s error=%s kind=%s at=%s",
            context.attempt_id,
            step_index,
            *error_label(exc),
            error_frames(exc),
        )
        return StepSources()
    _LOG.info(
        "apollo_practice_sources stage=lookup step=%s retrieved=%s survivors=%s",
        step_index,
        len(snippets),
        len(kept),
    )
    return sources


async def reload_step_sources(
    db: AsyncSession,
    *,
    context: StageContext,
    script: StoredScript,
    step_index: int,
    state: PracticeState,
) -> SourceBundle:
    """The stored sources that may still be shown, in their stored order.

    One that names a formula not yet revealed is left out here and not at lookup,
    so it comes back once the formula may be said.
    """
    stored = state.steps[step_index].sources
    if stored is None or not stored.chunk_ids:
        return SourceBundle()
    try:
        async with _lookup_session() as lookup:
            filters = await _filters(db, lookup, context, script, state)
            result = await lookup.execute(
                select(DocumentChunk, Document)
                .join(Document, Document.id == DocumentChunk.document_id)
                .where(
                    DocumentChunk.id.in_(stored.chunk_ids),
                    DocumentChunk.course_id == context.course_id,
                    *active_document_conditions(context.course_id),
                )
                .options(
                    defer(DocumentChunk.embedding),
                    defer(DocumentChunk.embedding_halfvec),
                    defer(Document.embedding),
                    defer(Document.content),
                    defer(Document.source_markdown),
                )
            )
            chunks = {
                int(chunk.id): _chunk_dict(chunk, document) for chunk, document in result.all()
            }
        packed = pack_context(
            [chunks[chunk_id] for chunk_id in stored.chunk_ids if chunk_id in chunks],
            token_budget=_TOKEN_BUDGET,
        )
        kept = [
            snippet
            for snippet in _survivors(packed, filters)
            if not any(
                names_withheld(part, filters.leaks)
                for part in (snippet.doc_title or "", snippet.section_path, snippet.text)
            )
        ]
    except Exception:
        _LOG.warning(
            "apollo_practice_sources_failed stage=reload attempt=%s step=%s",
            context.attempt_id,
            step_index,
            exc_info=True,
        )
        return SourceBundle()
    _LOG.info(
        "apollo_practice_sources stage=reload step=%s stored=%s survivors=%s",
        step_index,
        len(stored.chunk_ids),
        len(kept),
    )
    return SourceBundle(tuple(kept))


def _chunk_dict(chunk: DocumentChunk, document: Document) -> dict[str, Any]:
    """The chunk as hybrid search returns it, which is what ``pack_context`` reads."""
    meta = build_chunk_metadata(
        dict(cast("dict[str, Any]", document.metadata_ or {})), chunk.page_number
    )
    meta.update(
        {
            "document_id": document.id,
            "material_kind": document.material_kind,
            "kind": meta.get("kind") or document.material_kind,
        }
    )
    return {
        "chunk_id": chunk.id,
        "content": chunk.content,
        "page_number": chunk.page_number,
        "section_path": chunk.section_path,
        "chunk_type": chunk.chunk_type or "body",
        "figure_id": chunk.figure_id,
        "document_id": document.id,
        "doc_title": document.title,
        "material_kind": document.material_kind,
        "source_path": meta.get("source_pdf") or "",
        "week": meta.get("week"),
        "metadata": meta,
    }


def render_sources(
    reply: str, cited: Sequence[str], bundle: SourceBundle
) -> tuple[str, list[dict[str, Any]]]:
    """(the reply with its markers, the citation chips) from the ids the writer used."""
    offered = bundle.by_id()
    markers = {snippet.citation_marker for snippet in offered.values()}

    def only_survivors(match: re.Match[str]) -> str:
        return match[0] if match[1] in markers else ""

    def as_markers(match: re.Match[str]) -> str:
        found = [
            offered[source_id].citation_marker
            for source_id in SOURCE_ID.findall(match[0])
            if source_id in offered
        ]
        lead = " " if match[0].startswith(" ") else ""
        return lead + " ".join(found) if found else ""

    content = _REFERENCE.sub(as_markers, _MARKER_LIKE.sub(only_survivors, reply))
    chips = _structured_citations(
        bundle, [offered[source_id].citation_marker for source_id in cited if source_id in offered]
    )
    return content, chips


def source_note(item: StoredInput, survivors: Sequence[BundleSnippet]) -> str:
    """The input's source note, unless it describes a document that may not be shown."""
    source = item.source
    if source.kind != "material" or (
        source.doc_id is not None
        and any(_document_id_of(snippet) == source.doc_id for snippet in survivors)
    ):
        return source.note
    return WITHHELD_NOTE
