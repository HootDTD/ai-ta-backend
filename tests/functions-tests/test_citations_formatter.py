from __future__ import annotations

import types
from typing import Any

from citations.formatter import format_citations


def _snippet(
    sn_id: str,
    page: int,
    doc_short: str,
    source_path: str = "file.pdf",
    doc_title: str | None = None,
) -> Any:
    return types.SimpleNamespace(
        id=sn_id,
        page=page,
        doc_short=doc_short,
        source_path=source_path,
        doc_title=doc_title,
    )


def test_format_citations_labels_and_verification():
    slide_row = {
        "store_kind": "slides",
        "store_key": "/idx/slides",
        "page": 3,
        "bbox": [0, 0, 100, 200],
    }
    textbook_row = {
        "store_kind": None,
        "store_key": "/idx/textbook",
        "page": 10,
        "bbox": None,
    }
    store_meta = {
        "/idx/slides": {"kind": "slides", "average_confidence": 0.8},
        "/idx/textbook": {"kind": "textbook", "average_confidence": None},
    }
    citations = [
        {"id": "s1", "snippet": _snippet("s1", 3, "Slides Doc")},
        {"id": "s1_dup", "snippet": _snippet("s1", 3, "Slides Doc")},
        {"id": "t1", "snippet": _snippet("t1", 10, "Main Text")},
    ]

    id_to_row = {
        "s1": slide_row,
        "s1_dup": slide_row,
        "t1": textbook_row,
    }

    labels, structured = format_citations(citations, id_to_row, store_meta)

    assert labels[0] == "[Slides, p. 3]"
    assert "[Textbook, p. 10]" in labels
    assert len(structured) == 2  # duplicate slide entry deduped

    slide_entry = next(entry for entry in structured if entry["doc_type"] == "Slides")
    assert slide_entry["verified"] is False
    assert slide_entry["ocr_conf"] == 0.8
    assert slide_entry["bbox"] == [0.0, 0.0, 100.0, 200.0]

    text_entry = next(entry for entry in structured if entry["doc_type"] == "Textbook")
    assert text_entry["verified"] is True
    assert text_entry["ocr_conf"] is None


def test_format_citations_includes_weekly_teacher_metadata():
    slide_row = {
        "store_kind": "slides",
        "store_key": "upload-42",
        "page": 7,
        "bbox": None,
    }
    store_meta = {
        "upload-42": {
            "kind": "slides",
            "week": 4,
            "average_confidence": 0.91,
            "ocr_provider": "mathpix_selective_fallback",
            "teacher_upload_id": "42",
            "page_asset": {"storage_key": "teacher-uploads/42/page-0007.png"},
            "raw_latex": r"\int_0^1 x^2 \, dx",
        }
    }
    citations = [{"id": "s1", "snippet": _snippet("s1", 7, "Week 4 Slides")}]
    id_to_row = {"s1": slide_row}

    labels, structured = format_citations(citations, id_to_row, store_meta)

    assert labels == ["[Slides, Week 4, p. 7]"]
    assert structured[0]["week"] == 4
    assert structured[0]["ocr_provider"] == "mathpix_selective_fallback"
    assert structured[0]["teacher_upload_id"] == "42"
    assert structured[0]["page_asset"] == {"storage_key": "teacher-uploads/42/page-0007.png"}
    assert structured[0]["raw_latex"] == r"\int_0^1 x^2 \, dx"


def test_format_citations_prefers_truncated_document_title_and_keeps_dedupe():
    title = "An especially descriptive document title that exceeds the limit"
    slide_row = {
        "store_kind": "slides",
        "store_key": "upload-42",
        "page": 7,
        "bbox": None,
    }
    store_meta = {"upload-42": {"kind": "slides", "week": 4}}
    citations = [
        {
            "id": "s1",
            "snippet": _snippet("s1", 7, "Stable file label", doc_title=title),
        },
        {
            "id": "s1_dup",
            "snippet": _snippet("s1", 7, "Stable file label", doc_title=title),
        },
    ]
    id_to_row = {"s1": slide_row, "s1_dup": slide_row}

    labels, structured = format_citations(citations, id_to_row, store_meta)

    assert labels == [f"[{title[:30]}, Week 4, p. 7]"]
    assert len(structured) == 1
    assert structured[0]["file"] == "Stable file label"
    assert structured[0]["verified"] is False


def test_format_citations_uses_title_only_when_page_is_missing():
    citations = [
        {
            "id": "r1",
            "snippet": _snippet(
                "r1",
                0,
                "Reference file",
                doc_title="Course Reference",
            ),
        }
    ]
    id_to_row = {"r1": {"store_kind": "other", "store_key": "reference"}}
    store_meta = {"reference": {"kind": "other"}}

    labels, structured = format_citations(citations, id_to_row, store_meta)

    assert labels == ["[Course Reference]"]
    assert structured[0]["page"] is None


def test_format_citations_carries_page_excerpts():
    row = {"store_kind": "textbook", "store_key": "/idx/tb", "page": 253, "bbox": None}
    store_meta = {"/idx/tb": {"kind": "textbook"}}

    def sn(sn_id: str, text: Any) -> Any:
        s = _snippet(sn_id, 253, "Fluids")
        s.text = text
        return s

    citations = [
        {"id": "a", "snippet": sn("a", "The balloon is at rest,\n so the  net force is zero.")},
        {"id": "b", "snippet": sn("b", "Buoyancy equals the weight\n\nLaTeX:\nF_b = \\rho g V")},
        {"id": "c", "snippet": sn("c", "The balloon is at rest, so the net force is zero.")},
        {"id": "d", "snippet": sn("d", None)},
        {"id": "e", "snippet": sn("e", "  \n ")},
    ]
    _, structured = format_citations(citations, {k: row for k in "abcde"}, store_meta)

    assert len(structured) == 1
    # whitespace collapsed, LaTeX tail dropped, same-page chunks merged, duplicates and empties skipped
    assert structured[0]["excerpts"] == [
        "The balloon is at rest, so the net force is zero.",
        "Buoyancy equals the weight",
    ]
