"""Web textbook ingestion — published HTML lesson pages → chunk items.

Pure parsing, no network and no database: the caller supplies the HTML it
fetched and gets back a :class:`WebSection` whose ``items`` are duck-typed like
the PDF ingestor's layout items, so ``indexing.document_chunker`` maps them to
chunks 1:1.

Written against the EconGraphs "Intermediate Microeconomics" markup (a static
site): one ``<article>`` per lesson holding a ``div.subtitle`` breadcrumb
("Chapter 8 / <a>Chapter title</a>"), a numbered ``<h1>`` ("8.2 Title"), and a
``<section>`` of ``p`` / ``h2`` / ``h3`` / ``ul`` / ``figure`` blocks. Math is
TeX in the text itself (``$…$`` and ``\\(…\\)``). An interactive graph is a
``div.kg-container`` whose ``src`` names its spec file, followed by a
``div.onlyPrint`` link to the graph's standalone page.

Only the standard library is used (``html.parser``); see
``docs/architecture/knowledge/web-textbook-ingestion.md``.
"""

from __future__ import annotations

import hashlib
import logging
import posixpath
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

log = logging.getLogger(__name__)

# A chunk is one heading block; a block longer than this is split at a
# paragraph boundary so no single chunk dominates the context budget.
MAX_CHUNK_CHARS = 3200
# Text after a graph that is shorter than this is folded into the chunk that
# holds the graph instead of becoming a retrieval-poor fragment of its own.
MIN_TAIL_CHARS = 200

_LOCATOR_RE = re.compile(r"^\s*([0-9]+|[A-Z])\.(\d+)\s+(.*\S)\s*$", re.S)
_CHAPTER_RE = re.compile(r"\b(Chapter|Appendix)\s+([0-9]+|[A-Z])\b")
_WS_RE = re.compile(r"\s+")
_PAREN_MATH_RE = re.compile(r"\\\((.+?)\\\)", re.S)
_BRACKET_MATH_RE = re.compile(r"\\\[(.+?)\\\]", re.S)
# Characters that break the citation-marker grammar ``[Label, §N.M]``.
_TITLE_UNSAFE_RE = re.compile(r"[\[\],]")

_BLOCK_TAGS = {"p", "h2", "h3", "h4", "li", "blockquote", "pre", "td", "th", "dt", "dd"}
_HEADING_TAGS = {"h2", "h3", "h4"}
_SKIP_TAGS = {"script", "style", "noscript", "svg"}
_VOID_TAGS = {"br", "hr", "img", "meta", "link", "input"}


@dataclass(frozen=True)
class WebGraph:
    """One interactive graph occurrence in a lesson."""

    figure_id: str
    title: str
    url: str
    spec_url: str


@dataclass
class WebItem:
    """One chunk-to-be; attribute names match the PDF layout ``Item``."""

    id: str
    text: str
    section_path: list[str] = field(default_factory=list)
    type: str = "body"
    page: int | None = None
    figure_id: str | None = None
    source_pdf: str | None = None
    raw_text: str = ""


@dataclass
class WebSection:
    """A parsed lesson page."""

    url: str
    locator: str
    title: str
    chapter_label: str
    chapter_title: str
    items: list[WebItem]
    graphs: list[WebGraph]
    source_markdown: str
    content_sha256: str

    @property
    def document_title(self) -> str:
        """``"8.2 Title"`` with the marker-breaking characters removed."""
        return sanitize_title(f"{self.locator} {self.title}")


class WebTextbookParseError(ValueError):
    """The page does not look like a lesson (no article / numbered heading)."""


def sanitize_title(title: str) -> str:
    """Drop commas and square brackets, which the citation grammar reserves."""
    return _WS_RE.sub(" ", _TITLE_UNSAFE_RE.sub(" ", title or "")).strip()


def normalize_math(text: str) -> str:
    """Rewrite ``\\(…\\)`` / ``\\[…\\]`` to the ``$`` delimiters Hoot renders.

    The source writes display math with ``$$`` in Markdown, which its site
    generator emits as ``\\(…\\)`` inside a paragraph; multi-line or
    environment-bearing spans are therefore treated as display math.
    """

    def _paren(match: re.Match[str]) -> str:
        body = match.group(1).strip()
        display = "\n" in match.group(1) or "\\begin{" in body or "\\\\" in body
        return f"$${body}$$" if display else f"${body}$"

    text = _PAREN_MATH_RE.sub(_paren, text)
    return _BRACKET_MATH_RE.sub(lambda m: f"$${m.group(1).strip()}$$", text)


def _clean(text: str) -> str:
    return _WS_RE.sub(" ", normalize_math(text)).strip()


def same_site_url(href: str | None, base_url: str) -> str | None:
    """``href`` resolved against ``base_url``, if it is http(s) on the same host.

    Anything else (``javascript:``, another host, a protocol-relative link to
    one) is ``None``: graph links are stored and later framed or linked in the
    student UI, so the page's markup must not be able to point them elsewhere.
    """
    if not href:
        return None
    absolute = urljoin(base_url, href.strip())
    target, base = urlparse(absolute), urlparse(base_url)
    if target.scheme not in ("http", "https") or not target.netloc:
        return None
    if target.netloc.lower() != base.netloc.lower():
        return None
    return absolute


def figure_id_from_spec(spec_src: str) -> str:
    """``/topics/consumer/demand/x.yml`` → ``consumer/demand/x``."""
    path = urlparse(spec_src).path
    path = re.sub(r"\.(ya?ml|json)$", "", path, flags=re.I).strip("/")
    return re.sub(r"^topics/", "", path)


def _graph_title(figure_id: str) -> str:
    return figure_id.rsplit("/", 1)[-1].replace("_", " ").replace("-", " ").strip()


class _LessonParser(HTMLParser):
    """Collect a lesson's breadcrumb, heading and ordered content blocks."""

    def __init__(self, base_url: str) -> None:
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.h1: str = ""
        self.subtitle: str = ""
        # ("heading", level, text) | ("text", text) | ("graph", WebGraph)
        self.blocks: list[tuple] = []
        self._in_article = 0
        self._in_section = 0
        self._skip = 0
        self._buf: list[str] = []
        self._capture: str | None = None  # tag currently buffering text
        self._subtitle_depth = 0
        self._subtitle_done = False
        self._div_stack: list[str] = []
        self._pending_graph: dict | None = None
        self._list_prefix = ""

    # -- helpers ---------------------------------------------------------
    def _flush_text(self) -> None:
        text = _clean("".join(self._buf))
        self._buf = []
        if not text:
            return
        self.blocks.append(("text", f"{self._list_prefix}{text}"))

    def _emit_graph(self) -> None:
        pending = self._pending_graph
        self._pending_graph = None
        if not pending:
            return
        figure_id = pending["figure_id"]
        # Both URLs come from the page's own markup and are later served to
        # students, so only http(s) URLs on the lesson's own host are kept.
        spec_url = same_site_url(pending["src"], self.base_url) or ""
        url = same_site_url(pending.get("url"), self.base_url) or urljoin(
            self.base_url, f"/graphs/{figure_id}"
        )
        self.blocks.append(
            (
                "graph",
                WebGraph(
                    figure_id=figure_id, title=_graph_title(figure_id), url=url, spec_url=spec_url
                ),
            )
        )

    # -- HTMLParser hooks ------------------------------------------------
    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        classes = set(a.get("class", "").split())
        if tag in _SKIP_TAGS:
            self._skip += 1
            return
        if tag == "article":
            self._in_article += 1
            return
        if not self._in_article:
            return
        if tag == "h1":
            self._capture = "h1"
            self._buf = []
            return
        if tag == "div":
            kind = ""
            if "subtitle" in classes and not self._subtitle_done and not self._in_section:
                kind = "subtitle"
                self._capture = "subtitle"
                self._buf = []
            elif "kg-container" in classes and a.get("src"):
                # A new graph container: emit the one still pending first.
                self._emit_graph()
                self._pending_graph = {"src": a["src"], "figure_id": figure_id_from_spec(a["src"])}
            elif "onlyPrint" in classes:
                kind = "onlyprint"
            self._div_stack.append(kind)
            return
        if tag == "section":
            self._in_section += 1
            return
        if not self._in_section:
            return
        if tag == "a" and self._div_stack and self._div_stack[-1] == "onlyprint":
            href = a.get("href", "")
            if href and self._pending_graph is not None:
                self._pending_graph["url"] = href
            return
        if tag in _BLOCK_TAGS:
            if self._capture in _BLOCK_TAGS:
                self._flush_text()
            self._emit_graph()
            self._capture = tag
            self._buf = []
            self._list_prefix = "- " if tag == "li" else ""
            return
        if tag == "br":
            self._buf.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP_TAGS:
            self._skip = max(0, self._skip - 1)
            return
        if tag == "article":
            self._emit_graph()
            self._in_article = max(0, self._in_article - 1)
            return
        if not self._in_article:
            return
        if tag == "h1" and self._capture == "h1":
            self.h1 = _clean("".join(self._buf))
            self._buf = []
            self._capture = None
            return
        if tag == "div":
            kind = self._div_stack.pop() if self._div_stack else ""
            if kind == "subtitle":
                self.subtitle = _clean("".join(self._buf))
                self._buf = []
                self._capture = None
                self._subtitle_done = True
            elif kind == "onlyprint":
                self._buf = [] if self._capture is None else self._buf
                self._emit_graph()
            return
        if tag == "section":
            if self._capture in _BLOCK_TAGS:
                self._flush_text()
                self._capture = None
            self._emit_graph()
            self._in_section = max(0, self._in_section - 1)
            return
        if tag in _BLOCK_TAGS and self._capture == tag:
            if tag in _HEADING_TAGS:
                text = _clean("".join(self._buf))
                self._buf = []
                if text:
                    self.blocks.append(("heading", int(tag[1]), text))
            else:
                self._flush_text()
            self._capture = None
            self._list_prefix = ""

    def handle_data(self, data: str) -> None:
        if self._skip or not self._in_article:
            return
        if self._capture is None:
            return
        if self._div_stack and self._div_stack[-1] == "onlyprint":
            return
        self._buf.append(data)


def _chunk_blocks(
    blocks: list[tuple], *, locator: str, title: str, chapter_path: str
) -> list[WebItem]:
    """Group ordered blocks into chunks: one per heading block, split at graphs."""
    items: list[WebItem] = []
    section_head = f"{locator} {title}"
    subheads: list[str] = []
    parts: list[str] = []

    def _context() -> str:
        return section_head if not subheads else f"{section_head}: {' / '.join(subheads)}"

    def _path() -> list[str]:
        return [chapter_path, section_head, *subheads]

    def _flush(figure_id: str | None = None, *, allow_merge: bool = True) -> None:
        nonlocal parts
        body = "\n\n".join(parts).strip()
        parts = []
        if not body:
            return
        prev = items[-1] if items else None
        if (
            allow_merge
            and figure_id is None
            and len(body) < MIN_TAIL_CHARS
            and prev is not None
            and prev.figure_id is not None
            and prev.section_path == _path()
        ):
            prev.text = f"{prev.text}\n\n{body}"
            prev.raw_text = prev.text
            return
        text = f"{_context()}\n\n{body}"
        items.append(
            WebItem(
                id=f"{locator}:{len(items) + 1}",
                text=text,
                raw_text=text,
                section_path=_path(),
                figure_id=figure_id,
            )
        )

    for block in blocks:
        kind = block[0]
        if kind == "heading":
            _flush()
            level, text = block[1], block[2]
            # h2 resets the sub-heading trail; deeper levels extend it.
            depth = max(0, level - 2)
            subheads[:] = subheads[:depth] + [text]
        elif kind == "text":
            text = block[1]
            if parts and sum(len(p) for p in parts) + len(text) > MAX_CHUNK_CHARS:
                _flush(allow_merge=False)
            parts.append(text)
        elif kind == "graph":
            graph: WebGraph = block[1]
            parts.append(f"Interactive graph: {graph.title}.")
            _flush(graph.figure_id)
    _flush()
    return items


def parse_section(html: str, url: str) -> WebSection:
    """Parse one lesson page into a :class:`WebSection`.

    Raises :class:`WebTextbookParseError` when the page has no numbered
    ``<h1>`` (index pages, forewords) or yields no text.
    """
    parser = _LessonParser(url)
    parser.feed(html)
    parser.close()

    match = _LOCATOR_RE.match(parser.h1 or "")
    if not match:
        raise WebTextbookParseError(f"no numbered <h1> on {url!r} (got {parser.h1!r})")
    locator = f"{match.group(1)}.{match.group(2)}"
    title = sanitize_title(match.group(3))

    chapter = _CHAPTER_RE.search(parser.subtitle or "")
    chapter_label = (
        f"{chapter.group(1)} {chapter.group(2)}" if chapter else f"Chapter {match.group(1)}"
    )
    chapter_title = (
        sanitize_title(parser.subtitle.split("/", 1)[1]) if "/" in (parser.subtitle or "") else ""
    )
    chapter_path = f"{chapter_label}: {chapter_title}" if chapter_title else chapter_label

    items = _chunk_blocks(parser.blocks, locator=locator, title=title, chapter_path=chapter_path)
    if not items:
        raise WebTextbookParseError(f"no text extracted from {url!r}")

    graphs: list[WebGraph] = []
    seen: set[str] = set()
    for block in parser.blocks:
        if block[0] == "graph" and block[1].figure_id not in seen:
            seen.add(block[1].figure_id)
            graphs.append(block[1])

    source_markdown = "\n\n".join(item.text for item in items)
    log.debug(
        "web textbook: parsed %s (§%s) → %d chunks, %d graphs, %d chars",
        url,
        locator,
        len(items),
        len(graphs),
        len(source_markdown),
    )
    return WebSection(
        url=url,
        locator=locator,
        title=title,
        chapter_label=chapter_label,
        chapter_title=chapter_title,
        items=items,
        graphs=graphs,
        source_markdown=source_markdown,
        content_sha256=hashlib.sha256(html.encode("utf-8")).hexdigest(),
    )


@dataclass(frozen=True)
class TocLink:
    """One table-of-contents entry: its printed number, target and title."""

    number: str
    url: str
    title: str


class _TocParser(HTMLParser):
    """Pair each link with the ``.number`` element printed just before it."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.entries: list[tuple[str, str, str]] = []  # (number, href, title)
        self._number_depth = 0
        self._number_buf: list[str] = []
        self._last_number = ""
        self._href: str | None = None
        self._title_buf: list[str] = []
        self._stack: list[bool] = []  # True where the open element is a .number

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k: (v or "") for k, v in attrs}
        if tag in _VOID_TAGS:
            return
        is_number = "number" in a.get("class", "").split()
        self._stack.append(is_number)
        if is_number:
            self._number_depth += 1
            self._number_buf = []
        elif tag == "a" and a.get("href"):
            self._href = a["href"]
            self._title_buf = []

    def handle_endtag(self, tag: str) -> None:
        if tag in _VOID_TAGS or not self._stack:
            return
        if self._stack.pop():
            self._number_depth = max(0, self._number_depth - 1)
            self._last_number = _WS_RE.sub(" ", "".join(self._number_buf)).strip()
        elif tag == "a" and self._href is not None:
            title = _WS_RE.sub(" ", "".join(self._title_buf)).strip()
            self.entries.append((self._last_number, self._href, title))
            self._href = None
            self._last_number = ""

    def handle_data(self, data: str) -> None:
        if self._number_depth:
            self._number_buf.append(data)
        elif self._href is not None:
            self._title_buf.append(data)


def extract_toc_links(html: str, page_url: str) -> list[TocLink]:
    """Ordered, de-duplicated table-of-contents links that sit *below* ``page_url``.

    Used on the book index (→ chapter indexes, numbered ``4``) and on a chapter
    index (→ lessons, numbered ``8.2``). Targets are taken from the real links,
    never derived from titles, because the site's slugs differ from its display
    titles. Entries without a printed number (a foreword) keep ``number=""``.
    """
    parser = _TocParser()
    parser.feed(html)
    parser.close()
    base = page_url if page_url.endswith("/") else page_url + "/"
    out: list[TocLink] = []
    seen: set[str] = set()
    for number, href, title in parser.entries:
        if href.startswith(("#", "mailto:", "javascript:")):
            continue
        absolute = urljoin(base, href).split("#", 1)[0]
        # Dot segments are resolved before the scope check, so an absolute
        # link such as ".../book/../../other" cannot pass as "below the page".
        parts = urlparse(absolute)
        if ".." in parts.path.split("/"):
            path = posixpath.normpath(parts.path) + ("/" if parts.path.endswith("/") else "")
            absolute = parts._replace(path=path).geturl()
        if not absolute.startswith(base) or absolute.rstrip("/") == base.rstrip("/"):
            continue
        key = absolute.rstrip("/")
        if key in seen:
            continue
        seen.add(key)
        out.append(TocLink(number=number, url=key, title=title))
    return out
