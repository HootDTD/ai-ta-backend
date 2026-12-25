"""Citation-only course-material pointers for weak Apollo grade topics."""

from __future__ import annotations

from collections.abc import Collection, Sequence
from copy import deepcopy
from dataclasses import asdict, is_dataclass
from typing import Any

from apollo.hoot_bridge.reference_answer import _excluded_document_ids
from apollo.overseer.topic_score import (
    REFERENCE_TEXT_CREDIT_THRESHOLD,
    TopicCredit,
    TopicScoreResult,
)
from citations.formatter import DOC_TYPE_LABELS, clean_locator, safe_source_url
from config.contracts import BundleSnippet
from config.settings import get_citation_label
from database.session import read_only_session
from retrieval import retrieve_for_question

MAX_WEAK_TOPICS = 3
POINTERS_PER_TOPIC = 3
REMEDIATION_TOKEN_BUDGET = 800
# Passages the section view marks for one web-section pointer (same cap as a
# structured answer citation).
CHUNK_IDS_PER_POINTER = 3

_SOLUTION_DOC_KINDS = frozenset(
    {
        "answer_key",
        "authored_solution",
        "solution",
        "solution_manual",
        "solutions",
    }
)


def select_weak_topics(
    topic_score: TopicScoreResult,
    *,
    cap: int = MAX_WEAK_TOPICS,
) -> tuple[TopicCredit, ...]:
    """Graded topics at or below partial credit, weakest first, capped.

    Selection is by CREDIT, not only by the status label: the Jev node judge
    records a ``partial`` node (credit 0.6) with status ``covered``, so a
    status-only filter gave a 60%-scoring student no review pointers at all.
    ``partial``/``missing`` statuses still qualify whatever their credit;
    ``unprobed`` topics are not part of the grade and never qualify. The sort is
    stable, so equal-credit topics keep scorecard order.
    """
    weak = [
        topic
        for topic in topic_score.topics
        if topic.status != "unprobed"
        and (
            topic.status in {"partial", "missing"}
            or topic.credit <= REFERENCE_TEXT_CREDIT_THRESHOLD
        )
    ]
    return tuple(sorted(weak, key=lambda topic: topic.credit))[:cap]


def _as_mapping(snippet: BundleSnippet | dict[str, Any]) -> dict[str, Any]:
    if isinstance(snippet, dict):
        return snippet
    if is_dataclass(snippet):
        return asdict(snippet)
    raise TypeError("remediation snippets must be BundleSnippet values or dictionaries")


def _is_solution_bearing(
    snippet: BundleSnippet | dict[str, Any], excluded_document_ids: Collection[int] = ()
) -> bool:
    metadata = _as_mapping(snippet).get("metadata") or {}
    if not isinstance(metadata, dict):
        return False
    if _positive_int(metadata.get("document_id")) in excluded_document_ids:
        return True

    authored_role = str(metadata.get("authored_role") or "").strip().casefold()
    if authored_role == "solution":
        return True
    return any(
        str(metadata.get(key) or "").strip().casefold() in _SOLUTION_DOC_KINDS
        for key in ("doc_kind", "document_kind", "document_role", "kind", "material_kind")
    )


def _positive_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        # Through str, like the citation formatter: 7.9 is not document 7.
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


def _pointer(snippet: BundleSnippet | dict[str, Any]) -> dict[str, Any]:
    item = _as_mapping(snippet)
    raw_metadata = item.get("metadata")
    metadata = raw_metadata if isinstance(raw_metadata, dict) else {}
    page = item.get("page")
    page = page if isinstance(page, int) and not isinstance(page, bool) and page > 0 else None

    doc_id = metadata.get("document_id") or metadata.get("doc_id") or item.get("id")
    if doc_id in (None, ""):
        raise ValueError("remediation snippet has no document identifier")

    label = str(item.get("citation_marker") or "").strip()
    if not label:
        kind = (
            str(metadata.get("kind") or metadata.get("material_kind") or "textbook")
            .strip()
            .casefold()
        )
        doc_label = DOC_TYPE_LABELS.get(kind, get_citation_label())
        label = f"[{doc_label}, p. {page}]" if page is not None else f"[{doc_label}]"

    # teacher_upload_id (app.uploads.id) resolves the pointer to its stored
    # source PDF via GET /materials/file-url; None for pre-storage ingestion
    # paths, where the UI keeps the chip unlinked.
    raw_upload_id = metadata.get("teacher_upload_id")
    try:
        upload_id = int(raw_upload_id) if raw_upload_id not in (None, "") else None
    except (TypeError, ValueError):
        upload_id = None

    # A web-textbook section has no page and no stored PDF, so neither `page`
    # nor `upload_id` can open it. Its pointer carries the section's own link,
    # its printed number and the cited passage: what the UI needs to open the
    # stored section (GET /materials/section). Set only when the document id is
    # the real one — the section view is keyed on it, and the chunk-id fallback
    # above would open the wrong document.
    source_url = safe_source_url(metadata.get("source_url"))
    web_document_id = _positive_int(metadata.get("document_id")) if source_url else None
    if web_document_id is None:
        return {
            "doc_id": doc_id,
            "label": label,
            "page": page,
            "upload_id": upload_id,
            "source_url": None,
            "section": None,
            "chunk_ids": [],
        }
    chunk_id = _positive_int(item.get("id"))
    return {
        "doc_id": web_document_id,
        "label": label,
        "page": page,
        "upload_id": upload_id,
        "source_url": source_url,
        "section": clean_locator(metadata.get("section_locator")),
        "chunk_ids": [chunk_id] if chunk_id is not None else [],
    }


def _citation_pointers(
    snippets: Sequence[BundleSnippet | dict[str, Any]],
    excluded_document_ids: Collection[int] = (),
) -> list[dict[str, Any]]:
    pointers: list[dict[str, Any]] = []
    seen: dict[tuple[Any, str, int | None], dict[str, Any]] = {}
    for snippet in snippets:
        try:
            if _is_solution_bearing(snippet, excluded_document_ids):
                continue
            pointer = _pointer(snippet)
        except (TypeError, ValueError):
            if len(pointers) == POINTERS_PER_TOPIC:
                # Past the cap a snippet can only add a passage to a pointer
                # already kept; a malformed one adds nothing. Before the cap
                # it still fails the pass, as it always has.
                continue
            raise
        key = (pointer["doc_id"], pointer["label"], pointer["page"])
        kept = seen.get(key)
        if kept is not None:
            # Another passage of a web section already pointed at: one chip,
            # with this passage marked too.
            for chunk_id in pointer["chunk_ids"]:
                if (
                    chunk_id not in kept["chunk_ids"]
                    and len(kept["chunk_ids"]) < CHUNK_IDS_PER_POINTER
                ):
                    kept["chunk_ids"].append(chunk_id)
            continue
        if len(pointers) == POINTERS_PER_TOPIC:
            continue
        seen[key] = pointer
        pointers.append(pointer)
    return pointers


def _feedback_items_by_key(feedback: dict[str, Any]) -> dict[str, dict[str, Any]]:
    items = feedback.get("topic_feedback")
    if not isinstance(items, list):
        raise ValueError("structured feedback has no topic_feedback list")

    by_key: dict[str, dict[str, Any]] = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("canonical_key"), str):
            raise ValueError("structured feedback contains an invalid topic item")
        by_key[item["canonical_key"]] = item
    return by_key


async def add_remediation_reviews(
    *,
    search_space_id: int,
    topic_score: TopicScoreResult,
    feedback: dict[str, Any],
    grounding_bundle: dict[str, Any] | None,
) -> dict[str, Any] | None:
    """Return a fully decorated copy, or ``None`` when no complete pass exists.

    A non-null bundle is the only snippet source for that pass. Fresh per-topic
    retrieval is used only when the bundle is null. The caller owns the single
    failure-domain catch so exceptions can never escape into grading.
    """
    weak_topics = select_weak_topics(topic_score)
    if not weak_topics:
        return None

    decorated = deepcopy(feedback)
    feedback_by_key = _feedback_items_by_key(decorated)
    reviews: dict[str, list[dict[str, Any]]] = {}

    async with read_only_session() as lookup:
        excluded = await _excluded_document_ids(lookup, course_id=search_space_id)
        if grounding_bundle is not None:
            raw_snippets = grounding_bundle.get("snippets")
            if not isinstance(raw_snippets, list):
                raise ValueError("grounding bundle has no snippets list")
            pointers = _citation_pointers(raw_snippets, excluded)
            if not pointers:
                return None
            for topic in weak_topics:
                reviews[topic.canonical_key] = deepcopy(pointers)
        else:
            for topic in weak_topics:
                item = feedback_by_key.get(topic.canonical_key)
                if item is None:
                    raise ValueError("weak topic has no structured feedback item")
                label = topic.display_name or topic.canonical_key.replace("_", " ").replace(
                    ".", " "
                )
                snippets, _ = await retrieve_for_question(
                    query=f"{label}. {item['note']}",
                    keywords=[label],
                    search_space_id=search_space_id,
                    db_session=lookup,
                    top_k=POINTERS_PER_TOPIC,
                    token_budget=REMEDIATION_TOKEN_BUDGET,
                    citation_label=get_citation_label(),
                )
                pointers = _citation_pointers(snippets, excluded)
                if not pointers:
                    return None
                reviews[topic.canonical_key] = pointers

    for canonical_key, pointers in reviews.items():
        item = feedback_by_key.get(canonical_key)
        if item is None:
            raise ValueError("weak topic has no structured feedback item")
        item["review"] = pointers
    return decorated


__all__ = [
    "MAX_WEAK_TOPICS",
    "add_remediation_reviews",
    "select_weak_topics",
]
