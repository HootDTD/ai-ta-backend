"""Tests for scripts.ingest_web_textbook: cache, politeness guards, crawl, CLI.

No network: pages are written into the cache directory up front and the one
HTTP method is replaced where a "fetch" is needed.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import ingest_web_textbook as script

BOOK = "https://book.example/textbooks/micro/"

BOOK_INDEX = """<article><h1>The Book</h1>
<div class="chapter"><div class="number"></div><a href="./foreword.html">Foreword</a></div>
<div class="chapter_link"><div class="number">1 </div><a href="./part/one">One</a></div>
<div class="chapter_link"><div class="number">2 </div><a href="./part/two">Two</a></div>
</article>"""


def _chapter_index(number: int, slugs: list[str]) -> str:
    rows = "".join(
        f'<div class="chapter"><span class="number">{number}.{i}</span><a href="./{slug}">{slug}</a></div>'
        for i, slug in enumerate(slugs, start=1)
    )
    return f"<article><div class='chapter_number'>Chapter {number}</div>{rows}</article>"


def _lesson(number: str, title: str) -> str:
    return (
        f"<article><div class='subtitle'>Chapter {number.split('.')[0]} / <a href='./'>Chapter</a></div>"
        f"<h1>{number} {title}</h1><section><p>Body of {title}.</p></section></article>"
    )


def _seed_cache(root: Path, pages: dict[str, tuple[int, str]]) -> None:
    raw = root / "raw"
    raw.mkdir(parents=True, exist_ok=True)
    manifest = {}
    for url, (status, body) in pages.items():
        name = script.PageCache._file_name(url)
        (raw / name).write_text(body, encoding="utf-8")
        manifest[url] = {
            "url": url,
            "final_url": url,
            "status": status,
            "file": name,
            "fetched_at": "2026-12-19T06:00:00Z",
        }
    (root / "manifest.json").write_text(json.dumps(manifest))


@pytest.fixture
def cache_dir(tmp_path: Path) -> Path:
    base = BOOK.rstrip("/")
    _seed_cache(
        tmp_path,
        {
            BOOK: (200, BOOK_INDEX),
            f"{base}/part/one": (200, _chapter_index(1, ["alpha", "beta"])),
            f"{base}/part/two": (200, _chapter_index(2, ["gamma", "missing", "unnumbered"])),
            f"{base}/part/one/alpha": (200, _lesson("1.1", "Alpha")),
            f"{base}/part/one/beta": (200, _lesson("1.2", "Beta")),
            f"{base}/part/two/gamma": (200, _lesson("2.1", "Gamma")),
            f"{base}/part/two/unnumbered": (
                200,
                "<article><h1>No number</h1><section><p>x</p></section></article>",
            ),
        },
    )
    return tmp_path


@pytest.mark.parametrize(
    ("spec", "expected"),
    [
        (None, None),
        ("", None),
        ("4-9", {"4", "5", "6", "7", "8", "9"}),
        ("9-7", {"7", "8", "9"}),
        ("1, 3 ,a", {"1", "3", "A"}),
        ("2,5-6,B", {"2", "5", "6", "B"}),
    ],
)
def test_parse_chapter_filter(spec, expected):
    assert script.parse_chapter_filter(spec) == expected


def test_crawl_offline_parses_in_published_order_and_reports_skips(cache_dir):
    cache = script.PageCache(cache_dir, offline=True, delay=0)

    result = script.crawl(BOOK, cache, chapters=None)

    assert [s.locator for s, _ in result.sections] == ["1.1", "1.2", "2.1"]
    assert [c.number for c in result.chapters] == ["1", "2"]
    assert all(fetched_at is not None for _, fetched_at in result.sections)
    reasons = dict(result.skipped)
    base = BOOK.rstrip("/")
    assert reasons[f"{base}/foreword.html"] == "unnumbered index entry"
    assert "not in cache" in reasons[f"{base}/part/two/missing"]
    assert "no numbered <h1>" in reasons[f"{base}/part/two/unnumbered"]
    assert cache.fetched == 0


def test_crawl_chapter_filter_limits_what_is_read(cache_dir):
    cache = script.PageCache(cache_dir, offline=True, delay=0)

    result = script.crawl(BOOK, cache, chapters={"2"})

    assert [s.locator for s, _ in result.sections] == ["2.1"]
    assert [c.number for c in result.chapters] == ["2"]


def test_page_cache_fetches_once_then_serves_from_disk(tmp_path, monkeypatch):
    calls: list[str] = []

    def fake_http_get(self, url):
        calls.append(url)
        if url.endswith("/robots.txt"):
            record = {"url": url, "final_url": url, "status": 404, "file": "robots.txt"}
        else:
            name = self._file_name(url)
            (self.raw / name).write_text("<article>ok</article>")
            record = {
                "url": url,
                "final_url": url + "/",
                "status": 200,
                "file": name,
                "fetched_at": "2026-12-19T06:00:00Z",
            }
        self.manifest[url] = record
        return record

    monkeypatch.setattr(script.PageCache, "_http_get", fake_http_get)
    cache = script.PageCache(tmp_path, offline=False, delay=0)

    html, final, fetched_at = cache.get("https://book.example/a/b")
    cache.get("https://book.example/a/b")

    assert html == "<article>ok</article>"
    assert final == "https://book.example/a/b/"
    assert fetched_at is not None
    # robots.txt once per run (a 404 means no restrictions), the page once.
    assert calls == ["https://book.example/robots.txt", "https://book.example/a/b"]


def _robots_only(status: int, body: str):
    """A fake _http_get that serves robots.txt and fails on any other URL."""

    def fake(self, url):
        if not url.endswith("/robots.txt"):
            pytest.fail(f"must not fetch {url}")
        (self.raw / "robots.txt").write_text(body)
        record = {"url": url, "final_url": url, "status": status, "file": "robots.txt"}
        self.manifest[url] = record
        return record

    return fake


def test_page_cache_honours_robots_disallow(tmp_path, monkeypatch):
    monkeypatch.setattr(
        script.PageCache, "_http_get", _robots_only(200, "User-agent: *\nDisallow: /private/\n")
    )
    cache = script.PageCache(tmp_path, offline=False, delay=0)

    with pytest.raises(PermissionError, match="robots.txt disallows"):
        cache.get("https://book.example/private/page")


def test_page_cache_honours_rules_addressed_to_its_own_agent(tmp_path, monkeypatch):
    rules = "User-agent: course-material-indexer\nDisallow: /\n\nUser-agent: *\nAllow: /\n"
    monkeypatch.setattr(script.PageCache, "_http_get", _robots_only(200, rules))
    cache = script.PageCache(tmp_path, offline=False, delay=0)

    with pytest.raises(PermissionError, match="robots.txt disallows"):
        cache.get("https://book.example/a/b")


def test_page_cache_treats_a_robots_server_error_as_disallow(tmp_path, monkeypatch):
    monkeypatch.setattr(script.PageCache, "_http_get", _robots_only(503, "busy"))
    cache = script.PageCache(tmp_path, offline=False, delay=0)

    with pytest.raises(PermissionError, match="robots.txt disallows"):
        cache.get("https://book.example/a/b")


def test_page_cache_refresh_fetches_each_cached_page_once_more(tmp_path, monkeypatch):
    _seed_cache(tmp_path, {"https://book.example/a/b": (200, "<article>old</article>")})
    calls: list[str] = []

    def fake(self, url):
        calls.append(url)
        self._fresh.add(url)
        if url.endswith("/robots.txt"):
            record = {"url": url, "final_url": url, "status": 404, "file": "robots.txt"}
        else:
            name = self._file_name(url)
            (self.raw / name).write_text("<article>new</article>")
            record = {"url": url, "final_url": url, "status": 200, "file": name}
        self.manifest[url] = record
        return record

    monkeypatch.setattr(script.PageCache, "_http_get", fake)

    plain = script.PageCache(tmp_path, offline=False, delay=0)
    assert plain.get("https://book.example/a/b")[0] == "<article>old</article>"
    assert calls == []  # without --refresh the cached copy is used as is

    fresh = script.PageCache(tmp_path, offline=False, delay=0, refresh=True)
    assert fresh.get("https://book.example/a/b")[0] == "<article>new</article>"
    fresh.get("https://book.example/a/b")
    assert calls == ["https://book.example/robots.txt", "https://book.example/a/b"]
    # Offline wins: nothing can be refreshed without the network.
    assert script.PageCache(tmp_path, offline=True, delay=0, refresh=True).refresh is False


def test_a_network_error_skips_the_page_instead_of_ending_the_crawl(tmp_path, monkeypatch):
    import io
    import urllib.error

    base = BOOK.rstrip("/")
    _seed_cache(
        tmp_path,
        {
            BOOK: (200, BOOK_INDEX),
            f"{base}/part/one": (200, _chapter_index(1, ["alpha", "beta"])),
            f"{base}/part/two": (200, _chapter_index(2, [])),
            f"{base}/part/one/alpha": (200, _lesson("1.1", "Alpha")),
        },
    )

    def fake_urlopen(request, timeout=0):
        url = request.full_url
        if url.endswith("/robots.txt"):
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b""))  # type: ignore[arg-type]
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(script.urllib.request, "urlopen", fake_urlopen)
    cache = script.PageCache(tmp_path, offline=False, delay=0)

    result = script.crawl(BOOK, cache, chapters=None)

    assert [s.locator for s, _ in result.sections] == ["1.1"]
    assert "fetch failed" in dict(result.skipped)[f"{base}/part/one/beta"]
    # Still linked from the table of contents, so it must not be reported as vanished.
    assert f"{base}/part/one/beta" in result.linked


def test_index_reports_a_failed_section_and_exits_non_zero(cache_dir, monkeypatch, capsys):
    import argparse
    import asyncio
    from types import SimpleNamespace

    import knowledge.web_textbook_indexing as indexing

    crawled = script.crawl(BOOK, script.PageCache(cache_dir, offline=True, delay=0), chapters={"1"})
    seen_urls: list[set[str]] = []

    async def fake_require_course(db, course_id):
        return SimpleNamespace(id=course_id, name="ECON", slug="econ")

    async def fake_index(db, *, search_space_id, section, source_name, retrieved_at):
        if section.locator == "1.2":
            raise indexing.WebIndexError("could not be queued")
        return indexing.WebIndexResult(section.url, section.locator, indexing.INDEXED, 5, 1)

    async def fake_vanished(db, *, search_space_id, current_urls, url_prefix):
        seen_urls.append(set(current_urls))
        return []

    monkeypatch.setattr(indexing, "require_course", fake_require_course)
    monkeypatch.setattr(indexing, "index_web_section", fake_index)
    monkeypatch.setattr(indexing, "find_vanished_sections", fake_vanished)
    args = argparse.Namespace(
        database_url="sqlite+aiosqlite:///:memory:",
        course_id=1,
        expect_slug="econ",
        source_name="Example",
        chapters=None,
        book_url=BOOK,
    )

    code = asyncio.run(script._index(args, crawled))

    out = capsys.readouterr().out
    assert code == 1
    assert '"failed": 1' in out and '"indexed": 1' in out
    assert "FAILED" in out and "WebIndexError" in out
    # Every lesson the table of contents links counts as still present.
    assert seen_urls and crawled.linked <= seen_urls[0]


def test_index_refuses_a_course_with_another_slug(cache_dir, monkeypatch):
    import argparse
    import asyncio
    from types import SimpleNamespace

    import knowledge.web_textbook_indexing as indexing

    crawled = script.crawl(BOOK, script.PageCache(cache_dir, offline=True, delay=0), chapters={"1"})

    async def fake_require_course(db, course_id):
        return SimpleNamespace(id=course_id, name="Other", slug="some-other-course")

    monkeypatch.setattr(indexing, "require_course", fake_require_course)
    monkeypatch.setattr(
        indexing, "index_web_section", lambda *a, **k: pytest.fail("must not index")
    )
    args = argparse.Namespace(
        database_url="sqlite+aiosqlite:///:memory:",
        course_id=1,
        expect_slug="econ",
        source_name="Example",
        chapters=None,
        book_url=BOOK,
    )

    with pytest.raises(SystemExit, match="refusing to ingest"):
        asyncio.run(script._index(args, crawled))


def test_page_cache_raises_on_error_status(tmp_path):
    _seed_cache(tmp_path, {"https://book.example/gone": (404, "nope")})
    cache = script.PageCache(tmp_path, offline=True, delay=0)

    with pytest.raises(LookupError):
        cache.get("https://book.example/gone")


def test_file_name_is_flat_and_bounded():
    name = script.PageCache._file_name("https://book.example/a/b/" + "x" * 300)

    assert "/" not in name and name.endswith(".html") and len(name) <= 160
    assert script.PageCache._file_name("https://book.example/robots.txt") == "robots.txt"
    assert script.PageCache._file_name("https://book.example/") == "root.html"


def test_main_dry_run_needs_no_database_or_key(cache_dir, monkeypatch, capsys):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)

    code = script.main(
        [
            "--course-id",
            "1",
            "--book-url",
            BOOK,
            "--source-name",
            "Example",
            "--cache-dir",
            str(cache_dir),
            "--offline",
            "--dry-run",
            "--chapters",
            "1",
        ]
    )

    out = capsys.readouterr().out
    assert code == 0
    assert "crawled 1 chapters, 2 sections, 2 chunks, 0 graphs; fetched 0 pages" in out


def test_main_requires_explicit_course_and_real_run_needs_db(cache_dir, monkeypatch):
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    base = [
        "--book-url",
        BOOK,
        "--source-name",
        "Example",
        "--cache-dir",
        str(cache_dir),
        "--offline",
    ]

    with pytest.raises(SystemExit):  # no default course
        script.main(base)
    with pytest.raises(SystemExit):  # real run without a database URL
        script.main(["--course-id", "1", *base, "--database-url", ""])


def test_main_returns_error_when_nothing_parsed(tmp_path, capsys):
    _seed_cache(tmp_path, {BOOK: (200, "<article><h1>Empty book</h1></article>")})

    code = script.main(
        [
            "--course-id",
            "1",
            "--book-url",
            BOOK,
            "--source-name",
            "Example",
            "--cache-dir",
            str(tmp_path),
            "--offline",
            "--dry-run",
        ]
    )

    assert code == 1
    assert "nothing to ingest" in capsys.readouterr().out
