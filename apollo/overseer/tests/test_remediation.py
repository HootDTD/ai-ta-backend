from __future__ import annotations

from contextlib import asynccontextmanager
from copy import deepcopy
from typing import Literal
from unittest.mock import AsyncMock

import pytest

from apollo.overseer.remediation import (
    _as_mapping,
    _citation_pointers,
    _is_solution_bearing,
    _pointer,
    add_remediation_reviews,
    select_weak_topics,
)
from apollo.overseer.topic_score import TopicCredit, TopicScoreResult
from config.contracts import BundleSnippet

pytestmark = pytest.mark.unit


class _DB:
    @asynccontextmanager
    async def begin_nested(self):
        yield


def _topic(
    key: str,
    status: Literal["covered", "partial", "missing"],
    *,
    display_name: str | None = None,
) -> TopicCredit:
    credits = {"covered": 1.0, "partial": 0.4, "missing": 0.0}
    return TopicCredit(
        canonical_key=key,
        display_name=display_name,
        credit=credits[status],
        status=status,
        weight=0.2,
        misconceptions=(),
    )


def _score(*topics: TopicCredit) -> TopicScoreResult:
    return TopicScoreResult(
        score=40,
        letter="F",
        coverage_component=0.4,
        misconception_dock=0.0,
        topics=topics,
    )


def _feedback(*keys: str) -> dict:
    return {
        "headline": "Keep building.",
        "topic_feedback": [
            {"canonical_key": key, "note": f"Review {key}.", "quote": None} for key in keys
        ],
        "recap": [],
        "next_step": "Try the missing step.",
    }


def _snippet(
    snippet_id: str,
    *,
    document_id: int | None = None,
    metadata: dict | None = None,
) -> BundleSnippet:
    merged_metadata = dict(metadata or {})
    if document_id is not None:
        merged_metadata["document_id"] = document_id
    return BundleSnippet(
        id=snippet_id,
        type="body",
        page=12,
        section_path="3.2",
        text=f"Course material {snippet_id}",
        figure_id=None,
        why="hit",
        source_path="course.pdf",
        doc_title="Course Text",
        doc_short="Course Text",
        citation_marker="[Textbook, p. 12]",
        final_score={"final": 0.9},
        metadata=merged_metadata,
    )


def test_weak_topic_selection_is_weakest_first_and_caps_at_three():
    topics = (
        _topic("covered", "covered"),
        _topic("partial", "partial"),
        _topic("missing-1", "missing"),
        _topic("missing-2", "missing"),
        _topic("missing-3", "missing"),
    )

    selected = select_weak_topics(_score(*topics))

    assert [topic.canonical_key for topic in selected] == [
        "missing-1",
        "missing-2",
        "missing-3",
    ]


def test_weak_topic_selection_uses_credit_not_only_the_status_label():
    """Jev records a partial node (credit 0.6) with status ``covered``."""

    def credited(key: str, credit: float, status: str = "covered") -> TopicCredit:
        return TopicCredit(
            canonical_key=key,
            display_name=None,
            credit=credit,
            status=status,  # type: ignore[arg-type]
            weight=0.2,
            misconceptions=(),
        )

    topics = (
        credited("full", 1.0),
        credited("jev-partial-a", 0.6),
        credited("nearly", 0.9),
        credited("jev-partial-b", 0.6),
        credited("not-graded", 0.0, "unprobed"),
        credited("labelled-partial", 0.7, "partial"),
    )

    selected = select_weak_topics(_score(*topics))

    assert [topic.canonical_key for topic in selected] == [
        "jev-partial-a",
        "jev-partial-b",
        "labelled-partial",
    ]


def test_mapping_and_pointer_edge_cases():
    raw = {
        "id": "slides-chunk",
        "page": False,
        "citation_marker": "",
        "metadata": {"kind": "slides"},
    }

    assert _as_mapping(raw) is raw
    assert _pointer(raw) == {
        "doc_id": "slides-chunk",
        "label": "[Slides]",
        "page": None,
        "upload_id": None,
        "source_url": None,
        "section": None,
        "chunk_ids": [],
    }
    assert _is_solution_bearing({"id": "odd", "metadata": "not-a-mapping"}) is False

    with pytest.raises(TypeError, match="BundleSnippet values or dictionaries"):
        _as_mapping(object())  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="no document identifier"):
        _pointer({"id": "", "page": 1, "metadata": {}})


def test_pointer_carries_upload_id_from_chunk_metadata():
    """`teacher_upload_id` (stringified app.uploads.id in chunk metadata)
    surfaces as an int `upload_id` so the UI can link the chip to the stored
    source PDF; junk values degrade to None instead of raising."""
    raw = {
        "id": "chunk-1",
        "page": 4,
        "citation_marker": "[Notes, p. 4]",
        "metadata": {"document_id": 91, "teacher_upload_id": "17"},
    }
    assert _pointer(raw) == {
        "doc_id": 91,
        "label": "[Notes, p. 4]",
        "page": 4,
        "upload_id": 17,
        "source_url": None,
        "section": None,
        "chunk_ids": [],
    }

    raw["metadata"]["teacher_upload_id"] = "not-a-number"
    assert _pointer(raw)["upload_id"] is None


def test_pointer_kind_fallback_deduplicates_and_caps_results(monkeypatch):
    monkeypatch.setattr("apollo.overseer.remediation.get_citation_label", lambda: "Course Pack")
    snippets = [
        {"id": "one", "page": 2, "citation_marker": "", "metadata": {"kind": "custom"}},
        {"id": "one", "page": 2, "citation_marker": "", "metadata": {"kind": "custom"}},
        {"id": "two", "page": 3, "citation_marker": "[Notes, p. 3]", "metadata": {}},
        {"id": "three", "page": 4, "citation_marker": "[Notes, p. 4]", "metadata": {}},
        {"id": "four", "page": 5, "citation_marker": "[Notes, p. 5]", "metadata": {}},
    ]

    pdf_only = {"source_url": None, "section": None, "chunk_ids": []}
    assert _citation_pointers(snippets) == [
        {"doc_id": "one", "label": "[Course Pack, p. 2]", "page": 2, "upload_id": None, **pdf_only},
        {"doc_id": "two", "label": "[Notes, p. 3]", "page": 3, "upload_id": None, **pdf_only},
        {"doc_id": "three", "label": "[Notes, p. 4]", "page": 4, "upload_id": None, **pdf_only},
    ]


def test_an_unidentifiable_snippet_past_the_cap_does_not_abort_the_pass():
    kept = [
        {"id": name, "page": page, "citation_marker": f"[Notes, p. {page}]", "metadata": {}}
        for name, page in (("one", 2), ("two", 3), ("three", 4))
    ]
    nameless = {"id": "", "page": 9, "citation_marker": "[Notes, p. 9]", "metadata": {}}

    assert [p["doc_id"] for p in _citation_pointers([*kept, nameless])] == ["one", "two", "three"]
    # Before the cap it still fails the pass, as it always has.
    with pytest.raises(ValueError, match="no document identifier"):
        _citation_pointers([*kept[:2], nameless])
    # The same holds for something that is not a snippet at all.
    assert len(_citation_pointers([*kept, object()])) == 3  # type: ignore[list-item]
    with pytest.raises(TypeError, match="BundleSnippet values or dictionaries"):
        _citation_pointers([*kept[:2], object()])  # type: ignore[list-item]


# --------------------------------------------------------------------------- #
# Web-textbook sections: no page, no stored PDF, marker "[Label, §8.2]"
# --------------------------------------------------------------------------- #
_SECTION_URL = "https://book.example/textbooks/micro/consumer/demand/cobb_douglas"
_WEB_MARKER = "[Demand Functions for Cobb-Doug, §8.2]"


def _web_snippet(chunk_id: int, *, document_id: int | None = 31, **metadata) -> dict:
    """A web-section snippet as the session grounding bundle stores it."""
    return {
        "id": str(chunk_id),
        "page": 0,
        "citation_marker": _WEB_MARKER,
        "metadata": {
            "material_kind": "textbook",
            "source_kind": "web",
            "source_url": _SECTION_URL,
            "section_locator": "8.2",
            "document_id": document_id,
            **metadata,
        },
    }


def test_web_section_pointer_carries_the_section_link_not_a_page():
    assert _pointer(_web_snippet(7)) == {
        "doc_id": 31,
        "label": _WEB_MARKER,
        "page": None,
        "upload_id": None,
        "source_url": _SECTION_URL,
        "section": "8.2",
        "chunk_ids": [7],
    }


def test_web_section_pointer_from_a_packed_bundle_snippet():
    """End to end from retrieval's own packer: the marker is the section one
    and the page-less snippet never yields a "p. 0" pointer."""
    from retrieval.context_packer import pack_context

    chunk = {
        "chunk_id": 7,
        "content": "8.2 Demand Functions\n\nSpend a fixed share of income on each good.",
        "page_number": None,
        "section_path": "Chapter 8 > 8.2 Demand Functions",
        "chunk_type": "body",
        "figure_id": None,
        "doc_title": "8.2 Demand Functions for Cobb-Douglas Utility Functions",
        "material_kind": "textbook",
        "week": None,
        "source_path": "",
        "final_score": 0.9,
        "metadata": _web_snippet(7)["metadata"],
    }
    (snippet,) = pack_context([chunk], token_budget=800)

    pointer = _pointer(snippet)

    assert pointer["label"] == _WEB_MARKER
    assert pointer["page"] is None
    assert (pointer["doc_id"], pointer["source_url"], pointer["section"]) == (
        31,
        _SECTION_URL,
        "8.2",
    )
    assert pointer["chunk_ids"] == [7]


def test_two_passages_of_one_web_section_make_one_pointer_marking_both():
    pointers = _citation_pointers([_web_snippet(7), _web_snippet(8), _web_snippet(7)])

    assert len(pointers) == 1
    assert pointers[0]["chunk_ids"] == [7, 8]


def test_a_passage_past_the_pointer_cap_still_folds_into_its_kept_section():
    pages = [
        {"id": name, "page": page, "citation_marker": f"[Notes, p. {page}]", "metadata": {}}
        for name, page in (("one", 2), ("two", 3))
    ]
    pointers = _citation_pointers(
        [_web_snippet(7), *pages, _web_snippet(8), _web_snippet(9, document_id=44)]
    )

    assert [p["doc_id"] for p in pointers] == [31, "one", "two"]
    assert pointers[0]["chunk_ids"] == [7, 8]


def test_a_fractional_document_id_is_not_rounded_to_another_document():
    pointer = _pointer(_web_snippet(7, document_id=7.9))  # type: ignore[arg-type]

    assert pointer["source_url"] is None and pointer["chunk_ids"] == []
    assert pointer["doc_id"] == 7.9  # the plain-pointer fallback, as for a missing id


def test_web_section_pointer_marks_at_most_three_passages():
    pointers = _citation_pointers([_web_snippet(n) for n in (7, 8, 9, 10)])

    assert pointers[0]["chunk_ids"] == [7, 8, 9]


@pytest.mark.parametrize("bad_url", ["javascript:alert(1)", "/relative/path", "", None, 42])
def test_unsafe_source_url_never_reaches_the_pointer(bad_url):
    pointer = _pointer(_web_snippet(7, source_url=bad_url))

    assert (pointer["source_url"], pointer["section"], pointer["chunk_ids"]) == (None, None, [])


@pytest.mark.parametrize("junk", [True, "abc", 0, -4, None])
def test_web_pointer_ignores_a_chunk_id_that_is_not_a_positive_number(junk):
    snippet = _web_snippet(7)
    snippet["id"] = junk if junk is not None else "chunk-x"

    assert _pointer(snippet)["chunk_ids"] == []


def test_web_snippet_without_a_document_id_degrades_to_a_plain_pointer():
    """The section view is keyed on the document id; the chunk-id fallback
    must never be offered as one."""
    pointer = _pointer(_web_snippet(7, document_id=None))

    assert pointer["doc_id"] == "7"
    assert (pointer["source_url"], pointer["section"], pointer["chunk_ids"]) == (None, None, [])


@pytest.mark.asyncio
async def test_no_weak_topics_returns_none():
    assert (
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("covered", "covered")),
            feedback=_feedback("covered"),
            grounding_bundle=None,
        )
        is None
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("feedback", "message"),
    [
        ({}, "no topic_feedback list"),
        ({"topic_feedback": ["invalid"]}, "invalid topic item"),
    ],
)
async def test_invalid_feedback_shape_raises(feedback, message):
    with pytest.raises(ValueError, match=message):
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("weak", "missing")),
            feedback=feedback,
            grounding_bundle=None,
        )


@pytest.mark.asyncio
async def test_present_bundle_requires_snippets_list():
    with pytest.raises(ValueError, match="grounding bundle has no snippets list"):
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("weak", "missing")),
            feedback=_feedback("weak"),
            grounding_bundle={},
        )


@pytest.mark.asyncio
async def test_fresh_retrieval_requires_feedback_for_every_weak_topic():
    with pytest.raises(ValueError, match="weak topic has no structured feedback item"):
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("missing-from-feedback", "missing")),
            feedback=_feedback("another-topic"),
            grounding_bundle=None,
        )


@pytest.mark.asyncio
async def test_bundle_decoration_requires_feedback_for_every_weak_topic():
    with pytest.raises(ValueError, match="weak topic has no structured feedback item"):
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("missing-from-feedback", "missing")),
            feedback=_feedback("another-topic"),
            grounding_bundle={"snippets": [_snippet("chunk-1")]},
        )


@pytest.mark.asyncio
async def test_bundle_reuse_adds_citation_only_pointers_without_fresh_retrieval(monkeypatch):
    retrieve = AsyncMock()
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    feedback = _feedback("covered", "weak")

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(
            _topic("covered", "covered"),
            _topic("weak", "missing"),
        ),
        feedback=feedback,
        grounding_bundle={"snippets": [_snippet("chunk-1", document_id=91)]},
    )

    assert decorated is not None
    assert "review" not in decorated["topic_feedback"][0]
    assert decorated["topic_feedback"][1]["review"] == [
        {
            "doc_id": 91,
            "label": "[Textbook, p. 12]",
            "page": 12,
            "upload_id": None,
            "source_url": None,
            "section": None,
            "chunk_ids": [],
        }
    ]
    assert set(decorated["topic_feedback"][1]["review"][0]) == {
        "doc_id",
        "label",
        "page",
        "upload_id",
        # where a web section lives; still a pointer, never snippet text
        "source_url",
        "section",
        "chunk_ids",
    }
    assert "review" not in feedback["topic_feedback"][1]
    retrieve.assert_not_awaited()


@pytest.mark.asyncio
async def test_empty_present_bundle_never_falls_back_to_fresh_retrieval(monkeypatch):
    retrieve = AsyncMock(return_value=([_snippet("fresh")], {}))
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    feedback = _feedback("weak")
    before = deepcopy(feedback)

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(_topic("weak", "missing")),
        feedback=feedback,
        grounding_bundle={"snippets": []},
    )

    assert decorated is None
    assert feedback == before
    retrieve.assert_not_awaited()


@pytest.mark.asyncio
async def test_fresh_retrieval_is_capped_at_three_weak_topics(monkeypatch):
    retrieve = AsyncMock(return_value=([_snippet("chunk-1")], {}))
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    keys = tuple(f"weak-{index}" for index in range(5))

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(*(_topic(key, "missing", display_name=key) for key in keys)),
        feedback=_feedback(*keys),
        grounding_bundle=None,
    )

    assert decorated is not None
    assert retrieve.await_count == 3
    assert [
        item["canonical_key"] for item in decorated["topic_feedback"] if "review" in item
    ] == list(keys[:3])


@pytest.mark.asyncio
async def test_empty_retrieval_returns_no_decoration_and_preserves_feedback(monkeypatch):
    retrieve = AsyncMock(return_value=([], {}))
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    feedback = _feedback("weak")
    before = deepcopy(feedback)

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(_topic("weak", "missing")),
        feedback=feedback,
        grounding_bundle=None,
    )

    assert decorated is None
    assert feedback == before


@pytest.mark.asyncio
async def test_later_empty_retrieval_discards_all_topic_decorations(monkeypatch):
    retrieve = AsyncMock(side_effect=[([_snippet("first")], {}), ([], {})])
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    feedback = _feedback("weak-1", "weak-2")
    before = deepcopy(feedback)

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(
            _topic("weak-1", "missing"),
            _topic("weak-2", "partial"),
        ),
        feedback=feedback,
        grounding_bundle=None,
    )

    assert decorated is None
    assert feedback == before
    assert all("review" not in item for item in feedback["topic_feedback"])


@pytest.mark.asyncio
async def test_retrieval_failure_never_mutates_feedback(monkeypatch):
    monkeypatch.setattr(
        "apollo.overseer.remediation.retrieve_for_question",
        AsyncMock(side_effect=RuntimeError("retrieval unavailable")),
    )
    feedback = _feedback("weak")
    before = deepcopy(feedback)

    with pytest.raises(RuntimeError, match="retrieval unavailable"):
        await add_remediation_reviews(
            db=_DB(),  # type: ignore[arg-type]
            search_space_id=7,
            topic_score=_score(_topic("weak", "missing")),
            feedback=feedback,
            grounding_bundle=None,
        )

    assert feedback == before


@pytest.mark.asyncio
async def test_solution_documents_never_surface_in_review():
    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(_topic("weak", "missing")),
        feedback=_feedback("weak"),
        grounding_bundle={
            "snippets": [
                _snippet("solution", metadata={"authored_role": "solution"}),
                _snippet("answer-key", metadata={"doc_kind": "answer_key"}),
                _snippet("safe"),
            ]
        },
    )

    assert decorated is not None
    assert decorated["topic_feedback"][0]["review"] == [
        {
            "doc_id": "safe",
            "label": "[Textbook, p. 12]",
            "page": 12,
            "upload_id": None,
            "source_url": None,
            "section": None,
            "chunk_ids": [],
        }
    ]


@pytest.mark.asyncio
async def test_remediation_preserves_the_hoot_assisted_flag(monkeypatch):
    """INTERACTION5: the additive ``hoot_assisted`` key on a feedback item must
    survive the copy-on-success decoration (the pass only ADDS a ``review`` key)."""
    retrieve = AsyncMock()
    monkeypatch.setattr("apollo.overseer.remediation.retrieve_for_question", retrieve)
    feedback = {
        "headline": "Keep building.",
        "topic_feedback": [
            {
                "canonical_key": "weak",
                "note": "Review weak.",
                "quote": None,
                "hoot_assisted": True,
            }
        ],
        "recap": [],
        "next_step": "Teach it yourself.",
    }

    decorated = await add_remediation_reviews(
        db=_DB(),  # type: ignore[arg-type]
        search_space_id=7,
        topic_score=_score(_topic("weak", "missing")),
        feedback=feedback,
        grounding_bundle={"snippets": [_snippet("chunk-1", document_id=91)]},
    )

    assert decorated is not None
    item = decorated["topic_feedback"][0]
    assert item["hoot_assisted"] is True
    assert item["review"] == [
        {
            "doc_id": 91,
            "label": "[Textbook, p. 12]",
            "page": 12,
            "upload_id": None,
            "source_url": None,
            "section": None,
            "chunk_ids": [],
        }
    ]
    retrieve.assert_not_awaited()
