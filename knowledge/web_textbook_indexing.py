"""Index parsed web-textbook sections as student-visible textbook documents.

One :class:`~database.models.Document` per lesson page, ``material_kind``
``textbook`` and ``week=NULL`` so the visibility predicate
(``retrieval/document_visibility``) shows it as soon as it is READY. Like the
authored-sets indexer this reuses only the indexing CORE: no ``Upload`` row,
no supersede, no week activation.

The section URL and number ride in ``Document.metadata_`` (``source_url`` /
``section_locator``); retrieval surfaces them per chunk and the citation layer
turns them into a ``[Title, §8.2]`` marker and a link. Chunks carry no page
number. A chunk that sits at an interactive graph carries the graph's
``figure_id``; the graph's URLs live in the document's ``graphs`` map.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from citations.formatter import safe_source_url
from database.models import Course, Document, DocumentChunk
from indexing.checkpoint_indexer import build_doc_content, finalize_document
from indexing.connector_document import AITAConnectorDocument
from indexing.document_chunker import items_to_chunk_texts
from indexing.document_embedder import embed_text
from indexing.document_hashing import compute_content_hash, compute_unique_identifier_hash
from indexing.indexing_service import AITAIndexingService
from knowledge.web_textbook_ingestion import WebSection
from retrieval.document_visibility import active_document_conditions

log = logging.getLogger(__name__)

SOURCE_KIND_WEB = "web"

# Outcomes of indexing one section.
INDEXED = "indexed"
UPDATED = "updated"
UNCHANGED = "unchanged"
SKIPPED_DUPLICATE = "skipped_duplicate"


class WebIndexError(RuntimeError):
    """A section could not be written; never reported as unchanged or duplicate."""


@dataclass(frozen=True)
class WebIndexResult:
    url: str
    locator: str
    outcome: str
    document_id: int | None
    chunk_count: int


def section_unique_id(url: str) -> str:
    """Stable source identity: the section's canonical URL."""
    return f"web-textbook:{url.rstrip('/')}"


def section_metadata(
    section: WebSection, *, source_name: str, retrieved_at: datetime | None = None
) -> dict[str, Any]:
    """Document-level metadata for a web section (JSON-safe)."""
    stamp = (retrieved_at or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {
        "kind": "textbook",
        "source_kind": SOURCE_KIND_WEB,
        "source_name": source_name,
        "source_url": section.url,
        "section_locator": section.locator,
        "chapter_label": section.chapter_label,
        "chapter_title": section.chapter_title,
        "retrieved_at": stamp,
        "content_sha256": section.content_sha256,
        "graphs": {
            graph.figure_id: {"url": graph.url, "spec_url": graph.spec_url, "title": graph.title}
            for graph in section.graphs
        },
    }


def section_connector_document(
    section: WebSection,
    *,
    search_space_id: int,
    source_name: str,
    retrieved_at: datetime | None = None,
) -> AITAConnectorDocument:
    return AITAConnectorDocument(
        title=section.document_title,
        source_markdown=section.source_markdown,
        unique_id=section_unique_id(section.url),
        document_type="EDUCATIONAL_FILE",
        search_space_id=search_space_id,
        material_kind="textbook",
        should_summarize=False,
        page_count=None,
        week=None,
        metadata=section_metadata(section, source_name=source_name, retrieved_at=retrieved_at),
    )


async def require_course(db: AsyncSession, search_space_id: int) -> Course:
    """Return the target course or raise — ingest never creates or guesses one."""
    course = await db.get(Course, int(search_space_id))
    if course is None:
        raise ValueError(f"web textbook indexer: course {search_space_id} does not exist")
    return course


async def index_web_section(
    db: AsyncSession,
    *,
    search_space_id: int,
    section: WebSection,
    source_name: str,
    retrieved_at: datetime | None = None,
    embed_fn: Callable[[list[str]], list[list[float]]] | None = None,
    embed_one: Callable[[str], list[float]] | None = None,
) -> WebIndexResult:
    """Index one section; idempotent per URL + content.

    Re-running with unchanged text is a no-op; changed text re-embeds that
    section in place (same ``Document`` row, chunks replaced).
    """
    connector_doc = section_connector_document(
        section,
        search_space_id=search_space_id,
        source_name=source_name,
        retrieved_at=retrieved_at,
    )
    unique_hash = compute_unique_identifier_hash(connector_doc)
    content_hash = compute_content_hash(connector_doc)
    existing = (
        (await db.execute(select(Document).filter(Document.unique_identifier_hash == unique_hash)))
        .scalars()
        .first()
    )
    existed = existing is not None
    existing_id = int(existing.id) if existing is not None else None
    existing_hash = existing.content_hash if existing is not None else None

    # prepare_for_indexing swallows its own errors and returns nothing, which
    # looks the same as "nothing to do". The two are told apart below so a
    # failed write is never reported as an unchanged section.
    docs = await AITAIndexingService(db).prepare_for_indexing([connector_doc])
    if not docs:
        if existed:
            if existing_hash != content_hash:
                raise WebIndexError(
                    f"§{section.locator} changed but could not be queued for re-indexing "
                    f"(document {existing_id}); see the indexing service log"
                )
            log.debug("web textbook: §%s unchanged (%s)", section.locator, section.url)
            return WebIndexResult(section.url, section.locator, UNCHANGED, existing_id, 0)
        # Not known by URL, yet nothing queued: identical text already lives
        # under another source in this course (content-hash dedupe).
        dup = (
            (await db.execute(select(Document).filter(Document.content_hash == content_hash)))
            .scalars()
            .first()
        )
        if dup is None:
            raise WebIndexError(
                f"§{section.locator} could not be queued for indexing and is not a duplicate; "
                "see the indexing service log"
            )
        log.warning(
            "web textbook: §%s skipped — identical content already indexed as document %s",
            section.locator,
            dup.id,
        )
        return WebIndexResult(section.url, section.locator, SKIPPED_DUPLICATE, int(dup.id), 0)

    document_id = int(docs[0].id)
    chunk_pairs = items_to_chunk_texts(section.items)
    if not chunk_pairs:
        raise ValueError(f"web textbook indexer: no chunk texts for {section.url}")

    # Every web chunk is page-less, so the page-batched writer has nothing to
    # do; finalize_document embeds and persists the null-page chunks (replacing
    # any from an earlier run) and marks the document READY.
    doc_content = build_doc_content(chunk_pairs, fallback_title=connector_doc.title)
    doc_embedding = (embed_one or embed_text)(doc_content)
    await finalize_document(
        db,
        document_id=document_id,
        chunk_pairs=chunk_pairs,
        doc_content=doc_content,
        doc_embedding=doc_embedding,
        page_count=None,
        embed_fn=embed_fn,
    )
    await db.commit()
    outcome = UPDATED if existed else INDEXED
    log.info(
        "web textbook: %s §%s as document %s (%d chunks, %d graphs)",
        outcome,
        section.locator,
        document_id,
        len(chunk_pairs),
        len(section.graphs),
    )
    return WebIndexResult(section.url, section.locator, outcome, document_id, len(chunk_pairs))


async def find_vanished_sections(
    db: AsyncSession, *, search_space_id: int, current_urls: set[str], url_prefix: str
) -> list[tuple[int, str, str]]:
    """Web documents under ``url_prefix`` that the latest crawl no longer saw.

    Returned as ``(document_id, title, source_url)`` for the operator to act
    on; nothing is deleted here.
    """
    # Columns only: a full row carries the embedding and the source markdown.
    rows: Sequence[Any] = (
        await db.execute(
            select(Document.id, Document.title, Document.metadata_).where(
                Document.course_id == int(search_space_id)
            )
        )
    ).all()
    wanted = {u.rstrip("/") for u in current_urls}
    book = url_prefix.rstrip("/")
    out: list[tuple[int, str, str]] = []
    for doc_id, title, metadata in rows:
        meta: dict[str, Any] = dict(metadata or {})
        url = str(meta.get("source_url") or "").rstrip("/")
        # Under the book at a path boundary: ".../book2" is another book.
        if meta.get("source_kind") != SOURCE_KIND_WEB or not url.startswith(book + "/"):
            continue
        if url not in wanted:
            out.append((int(doc_id), str(title), url))
    return out


def split_chunk_context(content: str, document_title: str) -> tuple[str, str]:
    """Undo the context line the parser puts at the top of every chunk.

    Returns ``(sub_heading, body)``: ``"8.2 Title: Part / Deeper\\n\\nbody"`` →
    ``("Part / Deeper", "body")``. Text that does not open with the section's
    own title is returned whole, with no sub-heading.
    """
    head, sep, body = content.partition("\n\n")
    if not sep:
        return "", content
    title = document_title.strip()
    if head.strip() == title:
        return "", body
    if title and head.startswith(f"{title}: "):
        return head[len(title) + 2 :].strip(), body
    return "", content


async def load_web_section_view(db: AsyncSession, *, document_id: int) -> dict[str, Any] | None:
    """One web section as the student source view shows it, or ``None``.

    ``None`` unless the document exists, came from the web ingestor, and is
    visible to students (READY and week-gated like any other material). The
    caller checks course membership against the returned ``course_id``.
    """
    # Columns only: a full row carries the embedding and the source markdown.
    doc: Any = (
        await db.execute(
            select(Document.id, Document.course_id, Document.title, Document.metadata_).where(
                Document.id == int(document_id)
            )
        )
    ).first()
    if doc is None:
        return None
    meta: dict[str, Any] = dict(doc.metadata_ or {})
    if meta.get("source_kind") != SOURCE_KIND_WEB:
        return None
    visible = (
        await db.execute(
            select(Document.id).where(
                Document.id == doc.id, *active_document_conditions(int(doc.course_id))
            )
        )
    ).scalar_one_or_none()
    if visible is None:
        return None

    # Columns only: the embedding vectors are large and not needed here.
    rows = (
        await db.execute(
            select(DocumentChunk.id, DocumentChunk.content, DocumentChunk.figure_id)
            .where(DocumentChunk.document_id == doc.id)
            .order_by(DocumentChunk.id)
        )
    ).all()
    graphs: dict[str, Any] = meta.get("graphs") if isinstance(meta.get("graphs"), dict) else {}
    title = str(doc.title or "")
    chunks: list[dict[str, Any]] = []
    for chunk_id, content, figure_id in rows:
        heading, body = split_chunk_context(str(content or ""), title)
        graph = graphs.get(figure_id) if figure_id else None
        chunks.append(
            {
                "id": int(chunk_id),
                "heading": heading,
                "text": body,
                "figure_id": figure_id,
                # Stored from a third-party page: only http(s) URLs go out.
                "graph_url": safe_source_url(graph.get("url")) if isinstance(graph, dict) else None,
                "graph_title": graph.get("title") if isinstance(graph, dict) else None,
            }
        )
    log.debug("web textbook: section view for document %s (%d chunks)", doc.id, len(chunks))
    return {
        "course_id": int(doc.course_id),
        "doc_id": int(doc.id),
        "title": title,
        "section": meta.get("section_locator"),
        "source_url": safe_source_url(meta.get("source_url")),
        "source_name": meta.get("source_name"),
        "chapter_label": meta.get("chapter_label"),
        "chapter_title": meta.get("chapter_title"),
        "chunks": chunks,
    }
