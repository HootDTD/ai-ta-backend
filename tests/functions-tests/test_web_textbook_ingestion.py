"""Parser tests for knowledge.web_textbook_ingestion.

The fixtures are synthetic pages shaped like the real site's markup (article /
subtitle breadcrumb / numbered h1 / section of p, h2, ul and kg-container
figures). No published textbook text is committed.
"""

from __future__ import annotations

import pytest

from knowledge.web_textbook_ingestion import (
    MAX_CHUNK_CHARS,
    WebTextbookParseError,
    extract_toc_links,
    figure_id_from_spec,
    normalize_math,
    parse_section,
    sanitize_title,
)

BASE = "https://book.example/textbooks/micro"
LESSON_URL = f"{BASE}/consumer/demand/widgets"

LESSON_HTML = """<!DOCTYPE html>
<html><head><title>3.2 Widgets - Book</title>
<script>var ignored = "<p>not content</p>";</script></head>
<body>
<blockquote><em>Site-wide beta notice that must not be indexed.</em></blockquote>
<article>
    <div class="subtitle">
        Chapter 3
         / <a href="./">Demand, Supply &amp; [Other] Things</a>
    </div>
    <h1>3.2 Widgets, Gadgets [and] More</h1>
    <hr/>
    <section>
        <p>Intro with inline math $x_1 = 0$ and a display block
\\(\\begin{aligned}
a &amp;= b\\\\
c &amp;= d
\\end{aligned}\\)
ending the paragraph.</p>
<p>A short single-line formula \\(u(x) = x^2\\) stays inline. See <a href="https://elsewhere.example/x">this link</a>.</p>
<figure class="fullwidth clearfix">
<div id="123" class="kg-container" src="/topics/consumer/demand/widget_graph.yml" clearcolor="#fffff8"></div>
</figure>
<div style="text-align: right" class="onlyPrint">See interactive graph online  <b><a href="https://book.example/graphs/consumer/demand/widget_graph">here</a></b>.</div>
<p>Short tail.</p>
<h2 id="second-part">Second part</h2>
<p>Body of the second part, long enough to stand on its own as a chunk of text. PADDING</p>
<ul>
<li>First bullet with <strong>bold</strong> text</li>
<li>Second bullet</li>
</ul>
<h3 id="deeper">Deeper</h3>
<p>Nested heading body.</p>
<figure><div id="9" class="kg-container" src="/topics/consumer/demand/second_graph.yml"></div></figure>
    </section>
<div class="subtitle">Previous: <a href="intro">Introduction</a></div>
<div class="subtitle">Next: <a href="more">More</a></div>
</article>
<div class="watermark">Copyright footer that must not be indexed.</div>
</body></html>
""".replace("PADDING", "More words. " * 20)


def test_parse_section_reads_locator_title_and_chapter():
    section = parse_section(LESSON_HTML, LESSON_URL)

    assert section.url == LESSON_URL
    assert section.locator == "3.2"
    # Commas and brackets would break the "[Label, §N]" marker grammar.
    assert section.title == "Widgets Gadgets and More"
    assert section.document_title == "3.2 Widgets Gadgets and More"
    assert section.chapter_label == "Chapter 3"
    assert section.chapter_title == "Demand Supply & Other Things"
    assert len(section.content_sha256) == 64


def test_parse_section_excludes_chrome_and_scripts():
    section = parse_section(LESSON_HTML, LESSON_URL)
    text = section.source_markdown

    assert "beta notice" not in text
    assert "Copyright footer" not in text
    assert "not content" not in text
    assert "Previous:" not in text and "Next:" not in text
    assert "See interactive graph online" not in text


def test_parse_section_keeps_tex_and_normalizes_delimiters():
    section = parse_section(LESSON_HTML, LESSON_URL)
    first = section.items[0].text

    assert "$x_1 = 0$" in first
    # Multi-line / environment math becomes display math; entities are decoded.
    assert "$$\\begin{aligned} a &= b\\\\ c &= d \\end{aligned}$$" in first
    assert "$u(x) = x^2$" in first
    assert "\\(" not in first and "\\)" not in first
    # Link text survives, the href does not.
    assert "this link" in first and "elsewhere.example" not in first


def test_parse_section_chunks_by_heading_and_graph():
    section = parse_section(LESSON_HTML, LESSON_URL)
    items = section.items

    assert [item.figure_id for item in items] == [
        "consumer/demand/widget_graph",
        None,
        "consumer/demand/second_graph",
    ]
    assert all(item.page is None for item in items)
    assert all(item.type == "body" for item in items)
    assert [item.id for item in items] == ["3.2:1", "3.2:2", "3.2:3"]

    # Every chunk opens with its section (and sub-heading) for retrieval context.
    assert items[0].text.startswith("3.2 Widgets Gadgets and More\n\n")
    assert items[1].text.startswith("3.2 Widgets Gadgets and More: Second part\n\n")
    assert items[2].text.startswith("3.2 Widgets Gadgets and More: Second part / Deeper\n\n")

    assert items[0].section_path == [
        "Chapter 3: Demand Supply & Other Things",
        "3.2 Widgets Gadgets and More",
    ]
    assert items[2].section_path[-2:] == ["Second part", "Deeper"]

    # The graph is mentioned inline at its position, without a URL in the text.
    assert "Interactive graph: widget graph." in items[0].text
    assert "book.example/graphs" not in items[0].text
    # Text shorter than the tail threshold folds into the graph's chunk.
    assert items[0].text.endswith("Short tail.")
    assert "- First bullet with bold text" in items[1].text
    assert "- Second bullet" in items[1].text


def test_parse_section_collects_graph_links():
    section = parse_section(LESSON_HTML, LESSON_URL)
    graphs = {g.figure_id: g for g in section.graphs}

    first = graphs["consumer/demand/widget_graph"]
    assert first.url == "https://book.example/graphs/consumer/demand/widget_graph"
    assert first.spec_url == "https://book.example/topics/consumer/demand/widget_graph.yml"
    assert first.title == "widget graph"
    # No print link follows the second graph: the standalone URL is derived.
    second = graphs["consumer/demand/second_graph"]
    assert second.url == "https://book.example/graphs/consumer/demand/second_graph"


def test_parse_section_splits_oversized_blocks_at_paragraphs():
    paragraphs = "".join(f"<p>{'word ' * 150}para{i}</p>" for i in range(12))
    html = (
        "<article><div class='subtitle'>Chapter 1 / <a href='./'>Intro</a></div>"
        f"<h1>1.1 Long</h1><section>{paragraphs}</section></article>"
    )
    section = parse_section(html, f"{BASE}/a/b/long")

    assert len(section.items) > 1
    for item in section.items:
        body = item.text.split("\n\n", 1)[1]
        assert len(body) <= MAX_CHUNK_CHARS + 800  # one paragraph of slack
    joined = " ".join(item.text for item in section.items)
    assert all(f"para{i}" in joined for i in range(12))


def test_parse_section_accepts_appendix_locator():
    html = (
        "<article><div class='subtitle'>Appendix A / <a href='./'>Calculus</a></div>"
        "<h1>A.3 Partial Derivatives</h1><section><p>Body text.</p></section></article>"
    )
    section = parse_section(html, f"{BASE}/math/calc/partials")

    assert section.locator == "A.3"
    assert section.chapter_label == "Appendix A"


@pytest.mark.parametrize(
    "html",
    [
        "<html><body><p>No article here</p></body></html>",
        "<article><h1>Foreword</h1><section><p>Unnumbered page.</p></section></article>",
        "<article><h1>2.1 Empty</h1><section></section></article>",
    ],
)
def test_parse_section_rejects_non_lessons(html):
    with pytest.raises(WebTextbookParseError):
        parse_section(html, f"{BASE}/x/y/z")


def test_normalize_math_and_helpers():
    assert normalize_math("a \\(x\\) b") == "a $x$ b"
    assert normalize_math("\\[y = 2\\]") == "$$y = 2$$"
    assert normalize_math("plain $z$ text") == "plain $z$ text"
    assert sanitize_title(" A, B [C]  D ") == "A B C D"
    assert figure_id_from_spec("/topics/consumer/demand/x.yml") == "consumer/demand/x"
    assert figure_id_from_spec("https://h.example/topics/a/b.json") == "a/b"


BOOK_INDEX_HTML = """<article>
<h1>The Book</h1>
<div><div class="chapter"><div class="number"></div><a href="./foreword.html">Foreword</a></div></div>
<div class="subtitle">Part I</div>
<div class="chapter_link"><div class="number">1 </div><a href="./part_one/intro">Introduction</a></div>
<div class="chapter_link"><div class="number">2 </div><a href="./part_one/other_slug">Second Chapter Title</a></div>
<div class="chapter_link"><div class="number">A </div><a href="./math/calc">Calculus</a></div>
<a href="/">Home</a><a href="https://elsewhere.example/">Elsewhere</a><a href="#top">Top</a>
</article>"""

CHAPTER_INDEX_HTML = """<article>
<div class="subtitle"><a href="/textbooks/micro">The Book</a></div>
<div class="chapter_number">Chapter 2</div>
<div class="chapter"><span class="number">2.1</span><a href="./first">First</a></div>
<div class="chapter"><span class="number">2.2</span><a href="./second">Second</a></div>
<div class="chapter"><span class="number">2.2</span><a href="./second">Second (repeat)</a></div>
</article>"""


def test_extract_toc_links_book_index():
    links = extract_toc_links(BOOK_INDEX_HTML, f"{BASE}/")

    assert [(link.number, link.url, link.title) for link in links] == [
        ("", f"{BASE}/foreword.html", "Foreword"),
        ("1", f"{BASE}/part_one/intro", "Introduction"),
        ("2", f"{BASE}/part_one/other_slug", "Second Chapter Title"),
        ("A", f"{BASE}/math/calc", "Calculus"),
    ]


def test_extract_toc_links_chapter_index_dedupes_and_stays_below_page():
    # Without a trailing slash the page is still treated as a directory.
    links = extract_toc_links(CHAPTER_INDEX_HTML, f"{BASE}/part_one/other_slug")

    assert [(link.number, link.url) for link in links] == [
        ("2.1", f"{BASE}/part_one/other_slug/first"),
        ("2.2", f"{BASE}/part_one/other_slug/second"),
    ]


@pytest.mark.parametrize(
    "print_href",
    [
        "javascript:alert(document.cookie)",
        "https://evil.example/graphs/x",
        "//evil.example/graphs/x",
        "data:text/html,<script>1</script>",
    ],
)
def test_graph_links_never_leave_the_lesson_host(print_href):
    html = f"""<article><h1>3.1 Graphs</h1><section>
<p>Some text that introduces the graph well enough to be a paragraph of its own.</p>
<figure><div class="kg-container" src="//evil.example/topics/a/b.yml"></div></figure>
<div class="onlyPrint">See it <a href="{print_href}">here</a>.</div>
</section></article>"""

    section = parse_section(html, "https://book.example/textbooks/micro/a/b")

    (graph,) = section.graphs
    # The page's own link is refused; the graph falls back to its page on the book's host.
    assert graph.url == f"https://book.example/graphs/{graph.figure_id}"
    assert graph.spec_url == ""


def test_same_site_url():
    from knowledge.web_textbook_ingestion import same_site_url

    base = "https://book.example/textbooks/micro/a/b"
    assert same_site_url("/graphs/a", base) == "https://book.example/graphs/a"
    assert same_site_url("https://BOOK.example/graphs/a", base) == "https://BOOK.example/graphs/a"
    for bad in ("javascript:alert(1)", "//evil.example/a", "https://evil.example/a", "", None):
        assert same_site_url(bad, base) is None


def test_toc_links_cannot_escape_the_book_with_dot_segments():
    html = """<article>
<div class="chapter"><span class="number">1.1</span><a href="https://book.example/book/../../secret">x</a></div>
<div class="chapter"><span class="number">1.2</span><a href="https://book.example/book/ch/../ok">y</a></div>
</article>"""

    links = extract_toc_links(html, "https://book.example/book/")

    assert [link.url for link in links] == ["https://book.example/book/ok"]
