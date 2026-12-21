---
doc: rag-pipeline/citations-formatter
description: Source-labeling and structured-citation builder for the answer response (+ DOC_TYPE_LABELS).
owns:
  - citations/formatter.py
  - citations/__init__.py
related:
  - rag-pipeline/context-packer
  - rag-pipeline/main-ai
  - platform/http-server
last_verified: 2026-12-21
stub: false
---

# citations-formatter — response-side structured citations

Ownership moved here from the old `_overview.md` (`citations/**` is no longer
`_overview`-owned). `citations/__init__.py` re-exports `build_citation_info` and
`format_citations` (not `DOC_TYPE_LABELS`).

## Interface

- `build_citation_info(snippet, row, store_meta) -> dict` — `doc_type, file, page,
  bbox, excerpts, week, verified, label, store_key, ocr_*, page_asset, raw_latex,
  source_url, section, doc_id, chunk_ids`.
- `format_citations(entries, id_to_row, store_meta) -> (labels, structured)` —
  used by server.py to build response citation objects (dedupes on
  `(doc_type, file, page)`; a deduped entry's excerpt is merged into the kept
  one's `excerpts`).
- Module constant `DOC_TYPE_LABELS` (store-kind → display label) — imported by
  `retrieval/context_packer` for retrieval-time markers.
- `section_marker(doc_title, locator) -> "[Title, §8.2]"` and
  `clean_locator(value)` — the one builder of the section-anchored marker,
  shared with `context-packer` (`MARKER_LABEL_MAX_CHARS` = 30).

## Data flow

`doc_type` from `meta_entry.kind` or `store_kind` via `_doc_type_label`. A present
`snippet.doc_title` (first 30 characters) replaces the type in label shapes,
including `[Title]` without a page; untitled labels remain `[Notes, Week N, p. X]`
for notes/slides with `week>0`, else `[Type, p. X]`. A page-less source whose
`meta_entry` has `section_locator` (web textbook) is labelled `[Title, §8.2]`
and its `source_url` is returned so the client can link to the section;
`safe_source_url` drops anything that is not an absolute http(s) URL (also
used by the section view loader for `source_url` / `graph_url`).
`CITATION_MARKER_PATTERN` is the single definition of an inline marker
(`[Label, p. N]` or `[Title, §8.2]`), imported by `ai/main_ai`,
`ai/orchestrator` and `reports/ai_use/service` so the three cannot drift.
Web citations also carry `doc_id` (the document, for `GET /materials/section`)
and `chunk_ids`: one section marker covers every retrieved chunk of that
section, so only the `CHUNK_IDS_PER_CITATION` (3) best by `final_score` are
kept, best first. A PDF citation never gets a `doc_id` (it would reroute its
chip); its `chunk_ids` is empty.
`_normalize_page` and
`_normalize_bbox` coerce, with NaN guards on `store_key`/`store_kind`.

`excerpts` is the cited chunk text (`snippet.text`, whitespace collapsed, the
`\n\nLaTeX:\n` tail of equation chunks dropped, capped at
`EXCERPT_MAX_CHARS`=600), at most `EXCERPTS_PER_CITATION`=4 per page. The
student UI's source viewer finds them in the PDF's text layer and highlights
them — `bbox` cannot serve, because `app.chunks` has no bbox column, so it is
always null by the time a citation is built.

## Invariants & gotchas

- **`verified=True` ONLY for Textbook sources.**
- **Two distinct citation surfaces:** retrieval-time markers (`context-packer`,
  via `DOC_TYPE_LABELS`) vs answer-response structured citations
  (`format_citations`, at server.py).

## Related

`context-packer`, `main-ai` (`format_answer` marker enforcement),
`platform/http-server` (response assembly).
