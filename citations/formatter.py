from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple


DOC_TYPE_LABELS = {
    "textbook": "Textbook",
    "slides": "Slides",
    "notes": "Notes",
    "homework": "Homework",
    "exams": "Exam",
    "exam": "Exam",
    "other": "Reference",
}


# Label length shared by every marker shape (context_packer + this module).
MARKER_LABEL_MAX_CHARS = 30
# The one definition of an inline citation marker: "[Title, p. 12]" or, for
# page-less web sections, "[Title, §8.2]". Shared by answer validation
# (ai/main_ai, ai/orchestrator) and the AI-use report so they cannot drift.
CITATION_MARKER_PATTERN = r"\[[^,\[\]]+,\s*(?:p\.\s*[^\]]+|§\s*[^\s\],][^\],]*)\]"
# Characters the marker grammar reserves; a label never contains them.
_MARKER_UNSAFE = str.maketrans({",": " ", "[": " ", "]": " "})


def clean_locator(value: Any) -> Optional[str]:
    """A printable section number such as ``"8.2"`` / ``"A.1"``, else ``None``."""
    if value is None:
        return None
    text = "".join(str(value).split())
    if not text or any(ch in text for ch in ",[]"):
        return None
    return text[:16]


def section_marker(doc_title: str, locator: str) -> str:
    """Marker for a page-less, section-anchored source: ``[Title, §8.2]``.

    The title's own leading section number is dropped (the ``§`` part carries
    it) and reserved characters are removed, so the marker always matches the
    ``[Label, §N]`` grammar ``main_ai.format_answer`` recognises.
    """
    label = " ".join(str(doc_title or "").translate(_MARKER_UNSAFE).split())
    if label.startswith(f"{locator} "):
        label = label[len(locator) + 1 :]
    label = label[:MARKER_LABEL_MAX_CHARS].strip() or "Section"
    return f"[{label}, §{locator}]"


def safe_source_url(value: Any) -> Optional[str]:
    """Only absolute http(s) links are ever sent to a client."""
    if not isinstance(value, str):
        return None
    url = value.strip()
    return url if url.lower().startswith(("https://", "http://")) else None


def _positive_int(value: Any) -> Optional[int]:
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return None
    return number if number > 0 else None


# A web citation names its best-ranked chunks so the section view can mark
# them. One marker covers a whole section, and every retrieved chunk of that
# section shares it, so without a cap the view would highlight everything.
CHUNK_IDS_PER_CITATION = 3


def _snippet_score(snippet: Any) -> float:
    score = getattr(snippet, "final_score", None)
    if isinstance(score, dict):
        score = score.get("final")
    try:
        return float(score)
    except (TypeError, ValueError):
        return 0.0


def _doc_type_label(kind: Optional[str]) -> str:
    if not kind:
        return "Textbook"
    key = str(kind).strip().lower()
    return DOC_TYPE_LABELS.get(key, "Textbook")


def _normalize_page(page: Any) -> Optional[int]:
    if isinstance(page, bool):  # guard bool subclass of int
        return None
    if isinstance(page, (int, float)):
        try:
            page_int = int(page)
        except (TypeError, ValueError):
            return None
        return page_int if page_int > 0 else None
    return None


# The viewer highlights each excerpt on the cited page, so a few hundred
# characters are enough to locate the passage; the caps bound what every
# persisted assistant message carries.
EXCERPT_MAX_CHARS = 600
EXCERPTS_PER_CITATION = 4


def _excerpt(snippet: Any) -> Optional[str]:
    text = getattr(snippet, "text", None)
    if not isinstance(text, str):
        return None
    # Equation chunks append the Mathpix LaTeX after the page text; only the
    # page text can be found in the PDF's own text layer.
    text = text.split("\n\nLaTeX:\n", 1)[0]
    text = " ".join(text.split())
    if not text:
        return None
    return text[:EXCERPT_MAX_CHARS]


def _normalize_bbox(bbox: Any) -> Optional[List[float]]:
    if bbox is None:
        return None
    if isinstance(bbox, (list, tuple)):
        try:
            return [float(x) for x in bbox]
        except (TypeError, ValueError):
            return None
    if isinstance(bbox, str):
        try:
            data = json.loads(bbox)
        except json.JSONDecodeError:
            return None
        return _normalize_bbox(data)
    return None


def build_citation_info(
    snippet: Any,
    row: Optional[Any],
    store_meta: Dict[str, Dict[str, Any]],
) -> Dict[str, Any]:
    row_get = (
        row.get if hasattr(row, "get") else (lambda key, default=None: getattr(row, key, default))
    )  # type: ignore

    store_key = row_get("store_key", None)
    store_kind = row_get("store_kind", None)
    if isinstance(store_key, float) and store_key != store_key:  # NaN guard
        store_key = None
    if isinstance(store_kind, float) and store_kind != store_kind:
        store_kind = None
    meta_entry = store_meta.get(store_key) if store_key else None

    doc_type = _doc_type_label(meta_entry.get("kind") if meta_entry else store_kind)

    file_name = getattr(snippet, "doc_short", None) or getattr(snippet, "doc_title", None)
    if not file_name:
        source_path = getattr(snippet, "source_path", "") or row_get("source_path", "")
        if source_path:
            file_name = Path(str(source_path)).name
        else:
            file_name = str(getattr(snippet, "id", "citation"))

    page = getattr(snippet, "page", None)
    if page is None:
        page = row_get("page", None)
    page_norm = _normalize_page(page)

    bbox = row_get("bbox", None)
    bbox_norm = _normalize_bbox(bbox)

    ocr_conf = None
    if meta_entry is not None:
        ocr_conf = meta_entry.get("average_confidence")
        if isinstance(ocr_conf, (int, float)):
            ocr_conf = float(ocr_conf)
        else:
            ocr_conf = None

    verified = doc_type == "Textbook"

    week_info = None
    if meta_entry:
        raw_week = meta_entry.get("week")
        try:
            week_val = int(raw_week)
            if week_val > 0:
                week_info = week_val
        except (TypeError, ValueError):
            week_info = None

    ocr_provider = meta_entry.get("ocr_provider") if meta_entry else None
    teacher_upload_id = meta_entry.get("teacher_upload_id") if meta_entry else None
    page_asset = meta_entry.get("page_asset") if meta_entry else None
    raw_latex = meta_entry.get("raw_latex") if meta_entry else None

    source_url = safe_source_url(meta_entry.get("source_url")) if meta_entry else None
    section = clean_locator(meta_entry.get("section_locator")) if meta_entry else None
    # Only web sources get a document id here: a PDF citation links through its
    # upload id, and a stray doc_id would change which viewer the chip opens.
    doc_id = _positive_int(meta_entry.get("document_id")) if (meta_entry and source_url) else None
    chunk_id = _positive_int(getattr(snippet, "id", None)) if source_url else None

    doc_title = getattr(snippet, "doc_title", None) or ""
    label_name = doc_title[:MARKER_LABEL_MAX_CHARS] if doc_title else doc_type
    if doc_title and page_norm is None and section:
        label = section_marker(doc_title, section)
    elif doc_title and page_norm is None:
        label = f"[{label_name}]"
    elif doc_type in {"Notes", "Slides"} and week_info is not None:
        label = f"[{label_name}, Week {week_info}, p. {page_norm if isinstance(page_norm, int) else '?'}]"
    else:
        label = f"[{label_name}, p. {page_norm if isinstance(page_norm, int) else '?'}]"

    excerpt = _excerpt(snippet)

    return {
        "doc_type": doc_type,
        "file": file_name,
        "page": page_norm,
        "bbox": bbox_norm,
        "excerpts": [excerpt] if excerpt else [],
        "ocr_conf": ocr_conf,
        "ocr_provider": ocr_provider,
        "teacher_upload_id": teacher_upload_id,
        "week": week_info,
        "page_asset": page_asset,
        "raw_latex": raw_latex,
        "verified": verified,
        "label": label,
        "store_key": store_key,
        "source_url": source_url,
        "section": section,
        "doc_id": doc_id,
        "chunk_ids": [chunk_id] if chunk_id is not None else [],
        "chunk_score": _snippet_score(snippet),
    }


def format_citations(
    citations: Iterable[Dict[str, Any]],
    id_to_row: Optional[Dict[str, Any]],
    store_meta: Dict[str, Dict[str, Any]],
) -> Tuple[List[str], List[Dict[str, Any]]]:
    labels: List[str] = []
    structured: List[Dict[str, Any]] = []
    seen: set[Tuple[str, str, Optional[int]]] = set()
    by_key: Dict[Tuple[str, str, Optional[int]], Dict[str, Any]] = {}
    # (score, chunk id) per citation, ranked and capped once all are seen.
    ranked: Dict[Tuple[str, str, Optional[int]], List[Tuple[float, int]]] = {}

    for entry in citations:
        snippet = entry.get("snippet")
        if snippet is None:
            continue
        cid = entry.get("id")
        row = None
        if cid and id_to_row:
            row = id_to_row.get(cid)
        info = build_citation_info(snippet, row, store_meta)
        key = (info["doc_type"], info["file"], info["page"])
        if key in seen:
            # Same page cited through another chunk: keep its text so the
            # viewer highlights every passage the answer drew on.
            prior = by_key[key]
            for text in info["excerpts"]:
                if text not in prior["excerpts"] and len(prior["excerpts"]) < EXCERPTS_PER_CITATION:
                    prior["excerpts"].append(text)
            ranked[key].extend((info["chunk_score"], chunk_id) for chunk_id in info["chunk_ids"])
            continue
        seen.add(key)
        labels.append(info["label"])
        out = {
            k: info[k]
            for k in (
                "doc_type",
                "file",
                "page",
                "bbox",
                "ocr_conf",
                "ocr_provider",
                "teacher_upload_id",
                "week",
                "page_asset",
                "raw_latex",
                "verified",
                "label",
                "excerpts",
                "source_url",
                "section",
                "doc_id",
                "chunk_ids",
            )
        }
        by_key[key] = out
        ranked[key] = [(info["chunk_score"], chunk_id) for chunk_id in info["chunk_ids"]]
        structured.append(out)

    for key, out in by_key.items():
        best: List[int] = []
        # Stable sort: equal scores keep retrieval order.
        for _score, chunk_id in sorted(ranked[key], key=lambda pair: -pair[0]):
            if chunk_id not in best and len(best) < CHUNK_IDS_PER_CITATION:
                best.append(chunk_id)
        out["chunk_ids"] = best

    return labels, structured
