"""Section-anchored citations for page-less web sources: ``[Title, §8.2]``.

Covers every stage that touches the marker: chunk metadata whitelist →
context packer → ``format_answer`` validation → structured citation output.
"""

from __future__ import annotations

import pytest

from ai.main_ai import format_answer
from ai.orchestrator import CITATION_PATTERN
from citations.formatter import clean_locator, format_citations, section_marker
from config.contracts import BundleSnippet, ProposedSolution, ResearchBundle, ResearchMetadata
from retrieval.context_packer import pack_context
from retrieval.document_visibility import build_chunk_metadata

SECTION_URL = "https://book.example/textbooks/micro/consumer/demand/cobb_douglas"
WEB_DOC_META = {
    "kind": "textbook",
    "source_kind": "web",
    "source_name": "Example Micro",
    "source_url": SECTION_URL,
    "section_locator": "8.2",
    "graphs": {"consumer/demand/opt": {"url": "https://book.example/graphs/consumer/demand/opt"}},
}
WEB_TITLE = "8.2 Demand Functions for Cobb-Douglas Utility Functions"
WEB_MARKER = "[Demand Functions for Cobb-Doug, §8.2]"


def _web_chunk(chunk_id: int = 7, *, figure_id: str | None = None) -> dict:
    return {
        "chunk_id": chunk_id,
        "content": "8.2 Demand Functions\n\nSpend a fixed share of income on each good.",
        "page_number": None,
        "section_path": "Chapter 8 > 8.2 Demand Functions",
        "chunk_type": "body",
        "figure_id": figure_id,
        "doc_title": WEB_TITLE,
        "material_kind": "textbook",
        "week": None,
        "source_path": "",
        "final_score": 0.9,
        "metadata": {
            **build_chunk_metadata(WEB_DOC_META, None),
            "document_id": 31,
            "material_kind": "textbook",
        },
    }


def _solution(steps: str) -> ProposedSolution:
    return ProposedSolution(
        steps=steps,
        final_answers={},
        equations_used=[],
        assumptions=[],
        code=None,
        code_output=None,
        code_hash=None,
        vars_created=[],
    )


def _bundle(snippets: list[BundleSnippet]) -> ResearchBundle:
    return ResearchBundle(
        metadata=ResearchMetadata(final_query="q", original_query="q"),
        snippets=snippets,
        allowed_markers=[sn.citation_marker for sn in snippets],
    )


def test_build_chunk_metadata_whitelists_web_source_fields():
    meta = build_chunk_metadata(WEB_DOC_META, None)

    assert meta["source_kind"] == "web"
    assert meta["source_url"] == SECTION_URL
    assert meta["section_locator"] == "8.2"
    assert meta["material_kind"] == "textbook"
    # PDF-era documents simply lack the keys.
    assert build_chunk_metadata({"kind": "notes"}, 3)["source_url"] is None


@pytest.mark.parametrize(
    ("title", "locator", "expected"),
    [
        (WEB_TITLE, "8.2", WEB_MARKER),
        ("4.1 Preferences", "4.1", "[Preferences, §4.1]"),
        ("A.3 Partial Derivatives", "A.3", "[Partial Derivatives, §A.3]"),
        # Reserved characters never reach the label.
        ("9.5 Complements, Substitutes [again]", "9.5", "[Complements Substitutes again, §9.5]"),
        ("", "2.1", "[Section, §2.1]"),
    ],
)
def test_section_marker_shapes(title, locator, expected):
    marker = section_marker(title, locator)

    assert marker == expected
    assert CITATION_PATTERN.fullmatch(marker)


@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("8.2", "8.2"),
        (" A.1 ", "A.1"),
        (None, None),
        ("", None),
        ("8,2", None),
        ("[x]", None),
        (12, "12"),
    ],
)
def test_clean_locator(raw, clean):
    assert clean_locator(raw) == clean


def test_pack_context_builds_section_marker_for_web_chunk():
    snippets = pack_context([_web_chunk(figure_id="consumer/demand/opt")], token_budget=400)

    assert len(snippets) == 1
    snippet = snippets[0]
    assert snippet.citation_marker == WEB_MARKER
    assert snippet.page == 0
    assert snippet.figure_id == "consumer/demand/opt"
    assert snippet.metadata["source_url"] == SECTION_URL
    snippet.validate()


def test_pack_context_keeps_existing_marker_shapes():
    paged = {**_web_chunk(1), "page_number": 12, "metadata": {"material_kind": "textbook"}}
    pageless = {**_web_chunk(2), "metadata": {"material_kind": "textbook"}}
    weekly = {
        **_web_chunk(3),
        "page_number": 4,
        "doc_title": "Week 2 Notes",
        "material_kind": "notes",
        "week": 2,
        "metadata": {"material_kind": "notes"},
    }

    markers = [
        sn.citation_marker for sn in pack_context([paged, pageless, weekly], token_budget=800)
    ]

    assert markers == [
        f"[{WEB_TITLE[:30]}, p. 12]",
        f"[{WEB_TITLE[:30]}]",
        "[Week 2 Notes, Week 2, p. 4]",
    ]


@pytest.mark.parametrize(
    ("marker", "matches"),
    [
        ("[Textbook, p. 12]", True),
        (WEB_MARKER, True),
        ("[Partial Derivatives, §A.3]", True),
        ("[Title, § 8.2]", True),
        # Math and prose brackets must never be read as citations.
        ("[0, 1]", False),
        ("[a, b]", False),
        ("[Title, §]", False),
        ("[Title, §8.2, extra]", False),
        ("[Intermediate Micro]", False),
    ],
)
def test_marker_pattern_grammar(marker, matches):
    assert bool(CITATION_PATTERN.fullmatch(marker)) is matches


def test_format_answer_recognises_section_markers_and_strips_unknown():
    snippet = pack_context([_web_chunk()], token_budget=400)[0]
    steps = (
        f"You spend a fixed share of income on each good. {WEB_MARKER}\n\n"
        "The interval $[0, 1]$ is not a citation. [Made Up Section, §99.9]"
    )

    final = format_answer(_solution(steps), _bundle([snippet]), include_background=False)

    assert final.citations == [WEB_MARKER]
    assert "[Made Up Section, §99.9]" not in final.text
    assert "$[0, 1]$" in final.text
    # The cited paragraph is left alone: no rotated marker is appended to it.
    first_paragraph = final.text.split("\n\n")[0]
    assert first_paragraph.count(WEB_MARKER) == 1
    assert final.text.rstrip().endswith(f"Citations: {WEB_MARKER}")


def test_format_citations_emits_source_url_and_section_label():
    snippet = pack_context([_web_chunk()], token_budget=400)[0]
    store_meta = {"31": {"kind": "textbook", "source_url": SECTION_URL, "section_locator": "8.2"}}
    rows = {
        snippet.id: {
            "store_key": "31",
            "store_kind": "textbook",
            "page": snippet.page,
            "bbox": None,
        }
    }

    labels, structured = format_citations(
        [{"id": snippet.id, "snippet": snippet}], rows, store_meta
    )

    assert labels == [WEB_MARKER]
    citation = structured[0]
    assert citation["label"] == snippet.citation_marker
    assert citation["source_url"] == SECTION_URL
    assert citation["section"] == "8.2"
    assert citation["page"] is None
    assert citation["verified"] is True
    assert citation["teacher_upload_id"] is None
    # No document id in this store entry, so the chip can only link out.
    assert citation["doc_id"] is None
    assert citation["chunk_ids"] == [7]


@pytest.mark.parametrize(
    "bad_url", ["javascript:alert(1)", "/relative/path", "ftp://x.example/a", "", None, 5]
)
def test_format_citations_drops_unsafe_source_urls(bad_url):
    snippet = pack_context([_web_chunk()], token_budget=400)[0]
    store_meta = {"31": {"kind": "textbook", "source_url": bad_url, "section_locator": "8.2"}}
    rows = {snippet.id: {"store_key": "31", "store_kind": "textbook", "page": 0, "bbox": None}}

    _, structured = format_citations([{"id": snippet.id, "snippet": snippet}], rows, store_meta)

    assert structured[0]["source_url"] is None


def test_format_citations_pdf_citation_has_no_web_fields():
    snippet = BundleSnippet(
        id="1",
        type="body",
        page=7,
        section_path="",
        text="PDF text",
        figure_id=None,
        why="hit",
        source_path="notes.pdf",
        doc_title="Week 4 Slides",
        doc_short="Week 4 Slides",
        citation_marker="[Week 4 Slides, Week 4, p. 7]",
    )
    store_meta = {"k": {"kind": "slides", "week": 4, "teacher_upload_id": "17"}}
    rows = {"1": {"store_key": "k", "store_kind": "slides", "page": 7, "bbox": None}}

    labels, structured = format_citations([{"id": "1", "snippet": snippet}], rows, store_meta)

    assert labels == ["[Week 4 Slides, Week 4, p. 7]"]
    assert structured[0]["source_url"] is None
    assert structured[0]["section"] is None
    assert structured[0]["teacher_upload_id"] == "17"
    # A PDF citation never gains a doc_id: it would reroute its chip.
    assert structured[0]["doc_id"] is None
    assert structured[0]["chunk_ids"] == []


def test_format_citations_pdf_with_document_id_still_has_no_doc_id():
    snippet = BundleSnippet(
        id="1",
        type="body",
        page=7,
        section_path="",
        text="PDF text",
        figure_id=None,
        why="hit",
        source_path="notes.pdf",
        doc_title="Week 4 Slides",
        doc_short="Week 4 Slides",
        citation_marker="[Week 4 Slides, Week 4, p. 7]",
    )
    store_meta = {"k": {"kind": "slides", "week": 4, "teacher_upload_id": "17", "document_id": 91}}
    rows = {"1": {"store_key": "k", "store_kind": "slides", "page": 7, "bbox": None}}

    _, structured = format_citations([{"id": "1", "snippet": snippet}], rows, store_meta)

    assert structured[0]["doc_id"] is None
    assert structured[0]["chunk_ids"] == []


def test_format_citations_keeps_only_the_best_ranked_chunks_of_a_section():
    chunks = []
    for chunk_id, score in [(11, 0.2), (12, 0.9), (13, 0.5), (14, 0.7), (15, 0.1)]:
        chunk = _web_chunk(chunk_id)
        chunk["final_score"] = score
        chunk["content"] = f"8.2 Demand Functions\n\nPassage {chunk_id}."
        chunks.append(chunk)
    snippets = pack_context(chunks, token_budget=2000)
    store_meta = {
        "31": {
            "kind": "textbook",
            "source_url": SECTION_URL,
            "section_locator": "8.2",
            "document_id": 31,
        }
    }
    rows = {
        sn.id: {"store_key": "31", "store_kind": "textbook", "page": 0, "bbox": None}
        for sn in snippets
    }

    _, structured = format_citations(
        [{"id": sn.id, "snippet": sn} for sn in snippets], rows, store_meta
    )

    # Five chunks share the one section marker; the view marks the top three.
    assert len(structured) == 1
    assert structured[0]["chunk_ids"] == [12, 14, 13]
    assert "chunk_score" not in structured[0]


def test_server_structured_citations_carry_section_url():
    from server import _structured_citations_from_bundle

    snippets = pack_context([_web_chunk(7), _web_chunk(8)], token_budget=800)
    bundle = _bundle(snippets)

    structured = _structured_citations_from_bundle(bundle, [WEB_MARKER])

    # Two chunks of one section collapse into a single citation with both excerpts' text.
    assert len(structured) == 1
    assert structured[0]["label"] == WEB_MARKER
    assert structured[0]["source_url"] == SECTION_URL
    assert structured[0]["section"] == "8.2"
    # The section view needs the document and every chunk the answer drew on.
    assert structured[0]["doc_id"] == 31
    assert structured[0]["chunk_ids"] == [7, 8]


def test_server_keeps_a_web_document_and_an_upload_with_the_same_number_apart():
    """Document 412 (web) and upload 412 (PDF) are different sources."""
    from server import _structured_citations_from_bundle

    web = _web_chunk(7)
    web["metadata"]["document_id"] = 412
    pdf = {
        "chunk_id": 9,
        "content": "Budget sets from the slides.",
        "page_number": 4,
        "section_path": "",
        "chunk_type": "body",
        "figure_id": None,
        "doc_title": "Budget Slides",
        "material_kind": "slides",
        "week": None,
        "source_path": "",
        "final_score": 0.5,
        "metadata": {"material_kind": "slides", "teacher_upload_id": "412", "document_id": 77},
    }
    for order in ([web, pdf], [pdf, web]):
        snippets = pack_context(order, token_budget=2000)
        markers = [sn.citation_marker for sn in snippets]

        structured = _structured_citations_from_bundle(_bundle(snippets), markers)

        by_label = {c["label"]: c for c in structured}
        assert set(by_label) == {WEB_MARKER, "[Budget Slides, p. 4]"}, markers
        web_out, pdf_out = by_label[WEB_MARKER], by_label["[Budget Slides, p. 4]"]
        assert (web_out["source_url"], web_out["doc_id"], web_out["teacher_upload_id"]) == (
            SECTION_URL,
            412,
            None,
        )
        assert (pdf_out["source_url"], pdf_out["doc_id"], pdf_out["section"]) == (None, None, None)
        assert str(pdf_out["teacher_upload_id"]) == "412"
        assert pdf_out["chunk_ids"] == []


def test_ai_use_report_sees_section_markers():
    from reports.ai_use.service import extract_file_refs

    refs = extract_file_refs("See [Demand Functions, §8.2] and [Textbook, p. 12], not [0, 1].")

    assert refs == ["[Demand Functions, §8.2]", "[Textbook, p. 12]"]


def test_one_marker_pattern_is_shared():
    from ai import orchestrator
    from citations.formatter import CITATION_MARKER_PATTERN

    assert orchestrator.CITATION_PATTERN.pattern == CITATION_MARKER_PATTERN
