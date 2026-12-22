---
doc: knowledge/web-textbook-ingestion
description: Web textbook ingestion — stdlib HTML lesson parser plus the indexer that stores one page-less textbook Document per lesson, cited by section number and URL.
owns:
  - knowledge/web_textbook_ingestion.py
  - knowledge/web_textbook_indexing.py
related:
  - platform/ops-seed-scripts
  - indexing/connector-document
  - indexing/chunking-embedding
  - rag-pipeline/document-visibility
  - rag-pipeline/context-packer
  - rag-pipeline/citations-formatter
last_verified: 2026-12-21
stub: false
---

# knowledge/web-textbook-ingestion — published HTML lessons → textbook documents

A textbook that exists only as web pages (no PDF) is ingested lesson by lesson.
Driven by the operator CLI `scripts/ingest_web_textbook.py`
(`platform/ops-seed-scripts`); nothing on the request path imports it.

## Interface

`knowledge/web_textbook_ingestion.py` — pure, stdlib `html.parser`, no I/O:

- `parse_section(html, url) -> WebSection` (`url`, `locator` "8.2", `title`,
  `chapter_label`, `chapter_title`, `items`, `graphs`, `source_markdown`,
  `content_sha256`; `document_title` = `"8.2 Title"`). Raises
  `WebTextbookParseError` for a page with no `<article>`, no numbered `<h1>`, or
  no text.
- `extract_toc_links(html, page_url) -> list[TocLink]` — index-page links below
  the page, each with the number printed before it (chapter "8", lesson "8.2").
- `WebItem` (duck-types the indexing `Item`: `page=None`, `type="body"`,
  `section_path`, `figure_id`), `WebGraph` (`figure_id`, `title`, `url`,
  `spec_url`), helpers `normalize_math`, `sanitize_title`, `figure_id_from_spec`.

`knowledge/web_textbook_indexing.py` — DB side, reuses only the indexing core:

- `index_web_section(db, *, search_space_id, section, source_name, retrieved_at,
  embed_fn=None, embed_one=None) -> WebIndexResult` with outcome `indexed` /
  `updated` / `unchanged` / `skipped_duplicate`.
- `require_course(db, id)` (raises if the course is missing),
  `find_vanished_sections(...)` (reports, never deletes), `section_metadata`,
  `load_web_section_view(db, document_id=)` (read side of `GET
  /materials/section`: ordered chunks with the context line split off by
  `split_chunk_context`; `None` unless a visible web document),
  `section_connector_document`, `section_unique_id`.

## Data flow

`<article>` → ordered blocks (headings, paragraphs, list items, graphs) → one
chunk per heading block, split at `MAX_CHUNK_CHARS`; each chunk opens with a
context line (`"8.2 Title: Sub-heading"`). Math stays TeX: `\(…\)` / `\[…\]`
become `$…$` / `$$…$$`. A graph (`div.kg-container[src]`) becomes the sentence
`Interactive graph: <title>.` at its position and closes the chunk, which then
carries the graph's `figure_id` (its path, e.g. `consumer/demand/x`).

`index_web_section` builds an `AITAConnectorDocument` (`material_kind="textbook"`,
`week=None`, `unique_id="web-textbook:<url>"`) → `prepare_for_indexing` →
`items_to_chunk_texts` → `finalize_document`. No `Upload` row, no job queue.
`Document.metadata_` holds `source_kind="web"`, `source_url`, `section_locator`,
`source_name`, chapter label/title, `retrieved_at`, `content_sha256`, and
`graphs` (`figure_id` → `url`, `spec_url`, `title`).

## Invariants & gotchas

- **Chunks have no page number.** `page_number` is NULL, so every chunk is
  written by `finalize_document`; the page-batched writer is never called.
- **Citations are section-anchored**: `document-visibility.build_chunk_metadata`
  passes `source_url` / `section_locator` through, `context-packer` emits
  `[Title, §8.2]`, and `citations-formatter` returns `source_url` to the client.
- **Titles never contain `,` `[` `]`** (`sanitize_title`) — the marker grammar
  reserves them.
- **Idempotent per URL + text**: unchanged text is a no-op, changed text
  re-embeds the same `Document` row. Identical text under a second URL is
  skipped (course-wide content-hash dedupe), not duplicated.
- **Visible immediately**: textbook kind with `week=NULL` passes the visibility
  predicate as soon as the document is READY.
- The section view relies on chunk ids ascending in reading order (chunks of
  one section are inserted together, in order) and on the context line being
  exactly the document title, optionally followed by `: sub-headings`.
- Graph URLs live only in document metadata; chunk text names the graph but
  never embeds a link. `load_web_section_view` joins `chunk.figure_id` →
  `metadata.graphs` for the student section view.
- **Graph URLs are same-host only.** `same_site_url` keeps a graph's page and
  spec URL only when they are http(s) on the lesson's own host; otherwise the
  page falls back to `/graphs/<figure_id>` on that host and the spec is empty.
  The student UI frames these pages, so the textbook's markup must not be able
  to point them elsewhere. The loader also passes `source_url` / `graph_url`
  through `citations/formatter.safe_source_url`.
- **A failed write is an error, never "unchanged".** `prepare_for_indexing`
  swallows its own exceptions and returns nothing; `index_web_section` tells
  that apart from "nothing to do" (same content hash, or a real duplicate) and
  raises `WebIndexError` otherwise.
- Not refreshed on an unchanged section: `source_name`, `retrieved_at`, graph
  URLs. Chunk ids change whenever a section's text changes, so `chunk_ids` in
  older chat citations go stale (the section view then shows no highlight).
- Known parser limits: text directly inside a `<div>`, a `<figcaption>`, or
  after a nested list inside a list item is not captured.
- Only `<article>` content is read: site notices, navigation, scripts and the
  print-only graph link are excluded.
- Tests use synthetic pages shaped like the source markup; no published textbook
  text is committed.
