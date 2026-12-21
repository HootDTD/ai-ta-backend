"""Real-Postgres coverage of knowledge.web_textbook_indexing.

Embeddings are stubbed (no OpenAI call); everything else — document upsert,
page-less chunk persistence, dedupe, visibility — runs on pgvector.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from database.models import EMBEDDING_DIM, Course, Document, DocumentChunk
from knowledge.web_textbook_indexing import (
    INDEXED,
    SKIPPED_DUPLICATE,
    UNCHANGED,
    UPDATED,
    find_vanished_sections,
    index_web_section,
    load_web_section_view,
    require_course,
    section_metadata,
    section_unique_id,
    split_chunk_context,
)
from knowledge.web_textbook_ingestion import parse_section
from retrieval.document_visibility import active_document_conditions, build_chunk_metadata

BOOK = "https://book.example/textbooks/micro"
SOURCE_NAME = "Example Micro"


def _lesson_html(body: str = "Original body text about budget lines.", number: str = "7.3") -> str:
    return f"""<article>
<div class="subtitle">Chapter 7 / <a href="./">Utility Maximization</a></div>
<h1>{number} The Budget Set</h1>
<section>
<p>{body}</p>
<figure><div id="1" class="kg-container" src="/topics/consumer/budget/budget_set.yml"></div></figure>
<div class="onlyPrint">See <a href="https://book.example/graphs/consumer/budget/budget_set">here</a>.</div>
<h2 id="shifts">Shifts</h2>
<p>{"A longer passage about how the budget line shifts with income. " * 5}</p>
</section>
</article>"""


class _Embedder:
    """Counts calls and returns constant vectors of the right dimension."""

    def __init__(self) -> None:
        self.batch_calls: list[int] = []
        self.single_calls = 0

    def many(self, texts: list[str]) -> list[list[float]]:
        self.batch_calls.append(len(texts))
        return [[0.01] * EMBEDDING_DIM for _ in texts]

    def one(self, text: str) -> list[float]:
        self.single_calls += 1
        return [0.02] * EMBEDDING_DIM


async def _course(db_session, slug: str = "econ-web-test") -> Course:
    course = Course(name="ECON Test", slug=slug, subject_name="Microeconomics")
    db_session.add(course)
    await db_session.flush()
    return course


async def _index(db_session, course_id: int, html: str, url: str, embedder: _Embedder):
    section = parse_section(html, url)
    result = await index_web_section(
        db_session,
        search_space_id=course_id,
        section=section,
        source_name=SOURCE_NAME,
        retrieved_at=datetime(2026, 12, 19, 6, 0, tzinfo=UTC),
        embed_fn=embedder.many,
        embed_one=embedder.one,
    )
    return section, result


async def test_index_web_section_creates_visible_pageless_textbook_document(db_session):
    course = await _course(db_session)
    url = f"{BOOK}/consumer/optimization/budget_set"
    embedder = _Embedder()

    section, result = await _index(db_session, course.id, _lesson_html(), url, embedder)

    assert result.outcome == INDEXED
    assert result.locator == "7.3"
    assert result.chunk_count == len(section.items) == 2

    doc = await db_session.get(Document, result.document_id)
    assert doc.title == "7.3 The Budget Set"
    assert doc.material_kind == "textbook"
    assert doc.week is None
    assert doc.page_count is None
    assert doc.status == "ready"
    assert doc.course_id == course.id
    assert doc.metadata_["source_kind"] == "web"
    assert doc.metadata_["source_url"] == url
    assert doc.metadata_["section_locator"] == "7.3"
    assert doc.metadata_["source_name"] == SOURCE_NAME
    assert doc.metadata_["retrieved_at"] == "2026-12-19T06:00:00Z"
    assert doc.metadata_["graphs"] == {
        "consumer/budget/budget_set": {
            "url": "https://book.example/graphs/consumer/budget/budget_set",
            "spec_url": "https://book.example/topics/consumer/budget/budget_set.yml",
            "title": "budget set",
        }
    }

    chunks = (
        (
            await db_session.execute(
                select(DocumentChunk)
                .where(DocumentChunk.document_id == doc.id)
                .order_by(DocumentChunk.id)
            )
        )
        .scalars()
        .all()
    )
    assert [c.page_number for c in chunks] == [None, None]
    assert [c.figure_id for c in chunks] == ["consumer/budget/budget_set", None]
    assert all(c.course_id == course.id and c.chunk_type == "body" for c in chunks)
    assert chunks[0].content.startswith("7.3 The Budget Set\n\n")
    assert chunks[1].section_path.endswith("7.3 The Budget Set > Shifts")
    assert "Interactive graph: budget set." in chunks[0].content

    # Student-visible straight away: textbook kind, NULL week, READY.
    visible = (
        (
            await db_session.execute(
                select(Document.id).where(*active_document_conditions(course.id))
            )
        )
        .scalars()
        .all()
    )
    assert visible == [doc.id]

    # The retrieval-side whitelist surfaces the link and section number per chunk.
    chunk_meta = build_chunk_metadata(dict(doc.metadata_), chunks[0].page_number)
    assert chunk_meta["source_url"] == url
    assert chunk_meta["section_locator"] == "7.3"

    # One batched embed for the chunks, one for the document-level vector.
    assert embedder.batch_calls == [2]
    assert embedder.single_calls == 1


async def test_index_web_section_is_idempotent_and_updates_in_place(db_session):
    course = await _course(db_session, slug="econ-web-idempotent")
    url = f"{BOOK}/consumer/optimization/budget_set"
    embedder = _Embedder()

    _, first = await _index(db_session, course.id, _lesson_html(), url, embedder)
    _, again = await _index(db_session, course.id, _lesson_html(), url, embedder)

    assert again.outcome == UNCHANGED
    assert again.document_id == first.document_id
    assert again.chunk_count == 0
    assert embedder.batch_calls == [2]  # nothing re-embedded

    changed_html = _lesson_html(body="Revised body text, now with a new sentence about prices.")
    _, updated = await _index(db_session, course.id, changed_html, url, embedder)

    assert updated.outcome == UPDATED
    assert updated.document_id == first.document_id
    contents = (
        (
            await db_session.execute(
                select(DocumentChunk.content).where(DocumentChunk.document_id == first.document_id)
            )
        )
        .scalars()
        .all()
    )
    assert len(contents) == 2  # replaced, not appended
    assert any("Revised body text" in c for c in contents)
    assert not any("Original body text" in c for c in contents)
    doc_count = (
        await db_session.execute(
            select(func.count()).select_from(Document).where(Document.course_id == course.id)
        )
    ).scalar_one()
    assert doc_count == 1


async def test_index_web_section_skips_identical_content_under_another_url(db_session):
    course = await _course(db_session, slug="econ-web-dup")
    embedder = _Embedder()

    _, first = await _index(db_session, course.id, _lesson_html(), f"{BOOK}/a/b/one", embedder)
    _, dup = await _index(db_session, course.id, _lesson_html(), f"{BOOK}/a/b/two", embedder)

    assert first.outcome == INDEXED
    assert dup.outcome == SKIPPED_DUPLICATE
    assert dup.document_id == first.document_id


async def test_require_course_rejects_unknown_course(db_session):
    course = await _course(db_session, slug="econ-web-require")

    assert (await require_course(db_session, course.id)).id == course.id
    with pytest.raises(ValueError, match="does not exist"):
        await require_course(db_session, 987654321)


async def test_find_vanished_sections_reports_only_missing_web_documents(db_session):
    course = await _course(db_session, slug="econ-web-vanished")
    embedder = _Embedder()
    kept_url = f"{BOOK}/consumer/optimization/budget_set"
    gone_url = f"{BOOK}/consumer/optimization/old_page"
    await _index(db_session, course.id, _lesson_html(), kept_url, embedder)
    _, gone = await _index(
        db_session,
        course.id,
        _lesson_html(body="A different lesson entirely.", number="7.9"),
        gone_url,
        embedder,
    )
    # A PDF-era document in the same course must never be reported.
    db_session.add(
        Document(title="Slides", content="x", content_hash="vanished-pdf-hash", course_id=course.id)
    )
    await db_session.flush()

    vanished = await find_vanished_sections(
        db_session, search_space_id=course.id, current_urls={kept_url + "/"}, url_prefix=BOOK + "/"
    )

    assert vanished == [(gone.document_id, "7.9 The Budget Set", gone_url)]


def test_section_metadata_and_unique_id_are_stable():
    section = parse_section(_lesson_html(), f"{BOOK}/consumer/optimization/budget_set")

    meta = section_metadata(
        section, source_name=SOURCE_NAME, retrieved_at=datetime(2026, 1, 2, tzinfo=UTC)
    )

    assert meta["kind"] == "textbook"
    assert meta["chapter_label"] == "Chapter 7"
    assert meta["chapter_title"] == "Utility Maximization"
    assert meta["content_sha256"] == section.content_sha256
    assert section_unique_id(section.url + "/") == section_unique_id(section.url)


async def test_load_web_section_view_returns_chunks_in_order_without_context_lines(db_session):
    course = await _course(db_session, slug="econ-web-view")
    url = f"{BOOK}/consumer/optimization/budget_set"
    _, result = await _index(db_session, course.id, _lesson_html(), url, _Embedder())

    view = await load_web_section_view(db_session, document_id=result.document_id)

    assert view["course_id"] == course.id
    assert view["doc_id"] == result.document_id
    assert view["title"] == "7.3 The Budget Set"
    assert view["section"] == "7.3"
    assert view["source_url"] == url
    assert view["source_name"] == SOURCE_NAME
    assert view["chapter_label"] == "Chapter 7"
    assert view["chapter_title"] == "Utility Maximization"
    first, second = view["chunks"]
    assert first["id"] < second["id"]
    assert first["heading"] == ""
    assert first["text"].startswith("Original body text about budget lines.")
    assert "7.3 The Budget Set" not in first["text"]
    assert first["figure_id"] == "consumer/budget/budget_set"
    assert first["graph_url"] == "https://book.example/graphs/consumer/budget/budget_set"
    assert first["graph_title"] == "budget set"
    assert second["heading"] == "Shifts"
    assert second["text"].startswith("A longer passage about how the budget line shifts")
    assert second["figure_id"] is None and second["graph_url"] is None
    # Only what the viewer needs: no embeddings leave the database.
    assert set(first) == {"id", "heading", "text", "figure_id", "graph_url", "graph_title"}


async def test_load_web_section_view_hides_non_web_missing_and_unready_documents(db_session):
    course = await _course(db_session, slug="econ-web-view-hidden")
    pdf_doc = Document(
        title="Slides",
        content="x",
        content_hash="view-pdf-hash",
        course_id=course.id,
        status="ready",
    )
    db_session.add(pdf_doc)
    await db_session.flush()
    _, result = await _index(db_session, course.id, _lesson_html(), f"{BOOK}/a/b/c", _Embedder())

    assert await load_web_section_view(db_session, document_id=pdf_doc.id) is None
    assert await load_web_section_view(db_session, document_id=987654321) is None
    assert (await load_web_section_view(db_session, document_id=result.document_id)) is not None

    doc = await db_session.get(Document, result.document_id)
    doc.status = "processing"
    await db_session.flush()
    assert await load_web_section_view(db_session, document_id=result.document_id) is None


def test_split_chunk_context_handles_titles_with_colons():
    title = "9.6 Appendix A: Cost Minimization with Lagrange"

    assert split_chunk_context(f"{title}\n\nBody one.\n\nBody two.", title) == (
        "",
        "Body one.\n\nBody two.",
    )
    assert split_chunk_context(f"{title}: Setup / Details\n\nBody.", title) == (
        "Setup / Details",
        "Body.",
    )
    # Text that does not carry the context line is passed through untouched.
    assert split_chunk_context("Unrelated first paragraph.\n\nSecond.", title) == (
        "",
        "Unrelated first paragraph.\n\nSecond.",
    )
    assert split_chunk_context("One paragraph only.", title) == ("", "One paragraph only.")


async def test_a_failed_write_is_never_reported_as_unchanged_or_duplicate(db_session, monkeypatch):
    """prepare_for_indexing swallows its errors and returns nothing; that must surface."""
    from indexing.indexing_service import AITAIndexingService
    from knowledge.web_textbook_indexing import WebIndexError

    course = await _course(db_session, slug="econ-web-failed-write")
    embedder = _Embedder()
    url = f"{BOOK}/a/b/fails"
    await _index(db_session, course.id, _lesson_html(), url, embedder)

    async def _nothing(self, docs):
        return []

    monkeypatch.setattr(AITAIndexingService, "prepare_for_indexing", _nothing)

    # Same text: genuinely nothing to do.
    _, same = await _index(db_session, course.id, _lesson_html(), url, embedder)
    assert same.outcome == UNCHANGED
    # Changed text that could not be queued is an error, not "unchanged".
    with pytest.raises(WebIndexError, match="could not be queued"):
        await _index(db_session, course.id, _lesson_html(body="Edited body."), url, embedder)
    # A new page that could not be queued and duplicates nothing is an error too.
    with pytest.raises(WebIndexError, match="not a duplicate"):
        await _index(
            db_session,
            course.id,
            _lesson_html(body="Brand new lesson text.", number="7.8"),
            f"{BOOK}/a/b/new",
            embedder,
        )


async def test_find_vanished_sections_ignores_a_sibling_book(db_session):
    course = await _course(db_session, slug="econ-web-sibling")
    embedder = _Embedder()
    sibling_url = f"{BOOK}2/consumer/page"
    await _index(db_session, course.id, _lesson_html(), sibling_url, embedder)

    vanished = await find_vanished_sections(
        db_session, search_space_id=course.id, current_urls=set(), url_prefix=BOOK + "/"
    )

    assert vanished == []


async def test_load_web_section_view_serves_only_http_urls(db_session):
    course = await _course(db_session, slug="econ-web-view-urls")
    embedder = _Embedder()
    section, result = await _index(
        db_session, course.id, _lesson_html(), f"{BOOK}/a/b/urls", embedder
    )
    doc = await db_session.get(Document, result.document_id)
    meta = dict(doc.metadata_ or {})
    meta["source_url"] = "javascript:alert(1)"
    meta["graphs"] = {"g/one": {"url": "javascript:alert(2)", "title": "one"}}
    doc.metadata_ = meta
    chunk = (
        (
            await db_session.execute(
                select(DocumentChunk).where(DocumentChunk.document_id == doc.id).limit(1)
            )
        )
        .scalars()
        .one()
    )
    chunk.figure_id = "g/one"
    await db_session.flush()

    view = await load_web_section_view(db_session, document_id=result.document_id)

    assert view is not None
    assert view["source_url"] is None
    assert view["chunks"][0]["graph_url"] is None
    assert view["chunks"][0]["graph_title"] == "one"
