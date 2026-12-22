"""Ingest a web textbook (published HTML) into a course as textbook documents.

Crawls the book index → chapter indexes → lesson pages, parses each lesson with
``knowledge.web_textbook_ingestion`` and indexes it with
``knowledge.web_textbook_indexing`` — one student-visible ``Document`` per
lesson, cited as ``[Title, §8.2]`` with a link to the lesson URL.

Safe to re-run: a lesson whose text is unchanged is skipped, a changed one is
re-embedded in place, and lessons no longer linked from the site's table of
contents are REPORTED (never deleted). The target course must already exist
and is always named explicitly — there is no default course.

Raw pages are cached under ``--cache-dir`` (``manifest.json`` + ``raw/``). A
cached page is reused as is, with no expiry: a second run, or ``--offline``,
does not hit the site again and therefore CANNOT see changes on the site. Pass
``--refresh`` to fetch every page again and pick up edits, new lessons and
removed ones. Fetching is polite: one request per ``--delay`` seconds, a
generic User-Agent, and ``robots.txt`` is honoured when the site serves one.

A lesson that fails (fetch or indexing) is reported and the run carries on;
the exit code is then 1. A changed lesson whose embedding fails stays hidden
from students (status pending) until a re-run succeeds.

Usage:
  python -m scripts.ingest_web_textbook \\
      --database-url postgresql+asyncpg://USER:PASSWORD@HOST:PORT/postgres \\
      --course-id 1 \\
      --book-url https://www.econgraphs.org/textbooks/intermediate_micro/ \\
      --source-name "EconGraphs Intermediate Microeconomics" \\
      --chapters 4-9 --cache-dir ~/.cache/hoot/web-textbook

``--dry-run`` crawls and parses but opens no database connection.
``OPENAI_API_KEY`` must be set for a real run (embeddings).
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import logging
import os
import time
import urllib.error
import urllib.request
import urllib.robotparser
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlparse

from knowledge.web_textbook_ingestion import (
    TocLink,
    WebSection,
    WebTextbookParseError,
    extract_toc_links,
    parse_section,
)

log = logging.getLogger("ingest_web_textbook")

ROBOTS_AGENT = "course-material-indexer"
USER_AGENT = f"Mozilla/5.0 (compatible; {ROBOTS_AGENT}/0.1)"


class PageCache:
    """Disk cache of raw responses: ``manifest.json`` + ``raw/<slug>``."""

    def __init__(self, root: Path, *, offline: bool, delay: float, refresh: bool = False) -> None:
        self.root = root
        self.raw = root / "raw"
        self.offline = offline
        self.delay = delay
        # refresh: ignore what earlier runs cached and fetch each page once more.
        self.refresh = refresh and not offline
        self._fresh: set[str] = set()
        self.raw.mkdir(parents=True, exist_ok=True)
        self._manifest_path = root / "manifest.json"
        self.manifest: dict[str, dict] = (
            json.loads(self._manifest_path.read_text()) if self._manifest_path.exists() else {}
        )
        self._last_fetch = 0.0
        self._robots: urllib.robotparser.RobotFileParser | None = None
        self.fetched = 0

    @staticmethod
    def _file_name(url: str) -> str:
        path = urlparse(url).path.strip("/") or "root"
        slug = path.replace("/", "__")[:150]
        return slug if slug.endswith((".txt", ".xml")) else f"{slug}.html"

    def _http_get(self, url: str) -> dict:
        wait = self.delay - (time.monotonic() - self._last_fetch)
        if wait > 0:
            time.sleep(wait)
        request = urllib.request.Request(
            url, headers={"User-Agent": USER_AGENT, "Accept": "text/html,*/*"}
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                body, status, final = response.read(), response.status, response.geturl()
        except urllib.error.HTTPError as exc:
            body, status, final = exc.read(), exc.code, url
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            # DNS, refused connection, timeout: one page's problem, not the run's.
            raise LookupError(f"fetch failed for {url}: {exc}") from exc
        finally:
            self._last_fetch = time.monotonic()
        self.fetched += 1
        self._fresh.add(url)
        name = self._file_name(url)
        (self.raw / name).write_bytes(body)
        record = {
            "url": url,
            "final_url": final,
            "status": status,
            "bytes": len(body),
            "sha256": hashlib.sha256(body).hexdigest(),
            "file": name,
            "fetched_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        self.manifest[url] = record
        self._manifest_path.write_text(json.dumps(self.manifest, indent=1))
        return record

    def _allowed(self, url: str) -> bool:
        if self.offline:
            return True
        if self._robots is None:
            parsed = urlparse(url)
            robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
            # Always asked afresh when online: the rules may have changed, and
            # a cached error must not stand in for them.
            record = self._http_get(robots_url)
            status = int(record.get("status") or 0)
            parser = urllib.robotparser.RobotFileParser()
            if status == 200:
                parser.parse((self.raw / record["file"]).read_text(errors="replace").splitlines())
            elif 400 <= status < 500:
                # No robots.txt (404 and the like) means no crawl restrictions.
                parser.parse([])
            else:
                # The site could not say (5xx): assume nothing is allowed.
                parser.parse(["User-agent: *", "Disallow: /"])
            parser.modified()
            self._robots = parser
        # robotparser matches rules on the product token, not the full header.
        return self._robots.can_fetch(ROBOTS_AGENT, url)

    def get(self, url: str) -> tuple[str, str, datetime | None]:
        """Return ``(html, final_url, fetched_at)``; raise on a non-200 page."""
        record = self.manifest.get(url)
        stale = self.refresh and url not in self._fresh
        if record is None or record.get("status") != 200 or stale:
            if self.offline:
                raise LookupError(f"not in cache (offline): {url}")
            if not self._allowed(url):
                raise PermissionError(f"robots.txt disallows {url}")
            record = self._http_get(url)
        if record.get("status") != 200:
            raise LookupError(f"HTTP {record.get('status')} for {url}")
        html = (self.raw / record["file"]).read_text(encoding="utf-8", errors="replace")
        fetched_at: datetime | None = None
        try:
            fetched_at = datetime.strptime(record["fetched_at"], "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=UTC
            )
        except (KeyError, ValueError):
            fetched_at = None
        return html, record.get("final_url") or url, fetched_at


def parse_chapter_filter(spec: str | None) -> set[str] | None:
    """``"4-9,A"`` → ``{"4",…,"9","A"}``; ``None`` means every chapter."""
    if not spec:
        return None
    wanted: set[str] = set()
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part and all(p.strip().isdigit() for p in part.split("-", 1)):
            lo, hi = (int(p) for p in part.split("-", 1))
            wanted.update(str(n) for n in range(min(lo, hi), max(lo, hi) + 1))
        else:
            wanted.add(part.upper() if not part.isdigit() else part)
    return wanted


@dataclass
class CrawlResult:
    sections: list[tuple[WebSection, datetime | None]] = field(default_factory=list)
    skipped: list[tuple[str, str]] = field(default_factory=list)  # (url, reason)
    chapters: list[TocLink] = field(default_factory=list)
    # Every lesson URL the table of contents still links, parsed or not: a
    # lesson that merely failed to fetch this time has not vanished.
    linked: set[str] = field(default_factory=set)


def crawl(book_url: str, cache: PageCache, *, chapters: set[str] | None) -> CrawlResult:
    """Discover and parse lessons in published order."""
    result = CrawlResult()
    index_html, index_final, _ = cache.get(book_url)
    for chapter in extract_toc_links(index_html, index_final):
        number = chapter.number.strip().upper()
        if not number:
            result.skipped.append((chapter.url, "unnumbered index entry"))
            continue
        if chapters is not None and number not in chapters:
            continue
        result.chapters.append(chapter)
        try:
            chapter_html, chapter_final, _ = cache.get(chapter.url)
        except (LookupError, PermissionError) as exc:
            result.skipped.append((chapter.url, str(exc)))
            continue
        for lesson in extract_toc_links(chapter_html, chapter_final):
            result.linked.add(lesson.url)
            try:
                html, _final, fetched_at = cache.get(lesson.url)
                # The link as published is the citation target; redirects only
                # add a trailing slash.
                section = parse_section(html, lesson.url)
            except (LookupError, PermissionError, WebTextbookParseError) as exc:
                result.skipped.append((lesson.url, str(exc)))
                continue
            result.sections.append((section, fetched_at))
            log.info(
                "parsed §%s %s — %d chunks, %d graphs",
                section.locator,
                section.title,
                len(section.items),
                len(section.graphs),
            )
    return result


async def _index(args: argparse.Namespace, crawled: CrawlResult) -> int:
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from knowledge.web_textbook_indexing import (
        find_vanished_sections,
        index_web_section,
        require_course,
    )

    engine = create_async_engine(args.database_url, pool_pre_ping=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False)
    counts: dict[str, int] = {}
    chunks = 0
    failed: list[tuple[str, str]] = []
    # Host only: enough to catch a run aimed at the wrong database.
    log.info("database host: %s", urlparse(args.database_url).hostname or "?")
    try:
        async with session_factory() as db:
            course = await require_course(db, args.course_id)
            log.info("target course %s: %s (%s)", course.id, course.name, course.slug)
            if args.expect_slug and course.slug != args.expect_slug:
                raise SystemExit(
                    f"course {course.id} has slug {course.slug!r}, expected {args.expect_slug!r} — refusing to ingest"
                )
        for section, fetched_at in crawled.sections:
            # A fresh short session per section: the embedding call inside
            # must not sit on a long-lived connection.
            try:
                async with session_factory() as db:
                    outcome = await index_web_section(
                        db,
                        search_space_id=args.course_id,
                        section=section,
                        source_name=args.source_name,
                        retrieved_at=fetched_at,
                    )
            except Exception as exc:  # noqa: BLE001 - one section must not end the run
                log.error("§%s failed: %s", section.locator, exc)
                failed.append((section.url, f"{type(exc).__name__}: {exc}"))
                counts["failed"] = counts.get("failed", 0) + 1
                continue
            counts[outcome.outcome] = counts.get(outcome.outcome, 0) + 1
            chunks += outcome.chunk_count
        vanished: list[tuple[int, str, str]] = []
        if args.chapters is None:
            # Only a full-book crawl can tell that a lesson is gone, and only a
            # lesson the table of contents no longer links counts as gone.
            async with session_factory() as db:
                vanished = await find_vanished_sections(
                    db,
                    search_space_id=args.course_id,
                    current_urls={s.url for s, _ in crawled.sections} | crawled.linked,
                    url_prefix=args.book_url,
                )
    finally:
        await engine.dispose()

    print(
        f"course {args.course_id}: {json.dumps(counts, sort_keys=True)}; chunks written: {chunks}"
    )
    for url, reason in failed:
        print(f"FAILED {url}: {reason}")
    for doc_id, title, url in vanished:
        print(f"VANISHED from site (not deleted): document {doc_id} {title!r} {url}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument(
        "--course-id", type=int, required=True, help="Target app.courses.id (must exist)."
    )
    parser.add_argument("--expect-slug", default="", help="Abort unless the course has this slug.")
    parser.add_argument("--book-url", required=True, help="URL of the book's table of contents.")
    parser.add_argument(
        "--source-name", required=True, help="Human name of the book, stored in metadata."
    )
    parser.add_argument(
        "--chapters", default="", help='Chapter filter such as "4-9" or "1,2,A". Default: all.'
    )
    parser.add_argument(
        "--cache-dir", default="~/.cache/hoot/web-textbook", help="Raw page cache directory."
    )
    parser.add_argument(
        "--offline", action="store_true", help="Use only cached pages; never fetch."
    )
    parser.add_argument(
        "--refresh",
        action="store_true",
        help="Fetch every page again instead of reusing the cache (needed to see site changes).",
    )
    parser.add_argument(
        "--delay", type=float, default=1.0, help="Seconds between requests (default 1)."
    )
    parser.add_argument(
        "--database-url", default=os.getenv("SUPABASE_DB_URL", ""), help="Async SQLAlchemy URL."
    )
    parser.add_argument(
        "--dry-run", action="store_true", help="Crawl and parse only; no database, no embeddings."
    )
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)s %(name)s: %(message)s",
    )

    args.chapters = parse_chapter_filter(args.chapters)
    cache = PageCache(
        Path(args.cache_dir).expanduser(),
        offline=args.offline,
        delay=args.delay,
        refresh=args.refresh,
    )
    try:
        crawled = crawl(args.book_url, cache, chapters=args.chapters)
    except (LookupError, PermissionError) as exc:
        print(f"could not read the book's table of contents: {exc}")
        return 1

    total_chunks = sum(len(s.items) for s, _ in crawled.sections)
    total_graphs = sum(len(s.graphs) for s, _ in crawled.sections)
    print(
        f"crawled {len(crawled.chapters)} chapters, {len(crawled.sections)} sections, "
        f"{total_chunks} chunks, {total_graphs} graphs; fetched {cache.fetched} pages; "
        f"skipped {len(crawled.skipped)}"
    )
    for url, reason in crawled.skipped:
        print(f"SKIPPED {url}: {reason}")
    if not crawled.sections:
        print("nothing to ingest")
        return 1
    if args.dry_run:
        return 0
    if not args.database_url:
        parser.error("--database-url (or SUPABASE_DB_URL) is required unless --dry-run")
    if not os.getenv("OPENAI_API_KEY"):
        parser.error("OPENAI_API_KEY must be set for embeddings")
    return asyncio.run(_index(args, crawled))


if __name__ == "__main__":
    raise SystemExit(main())
