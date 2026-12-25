"""A failed model call in ``ai.main_ai`` is logged by its class, never by its text."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest

import ai.main_ai as mai
from config.contracts import BundleSnippet, ParsedTask, ResearchBundle, ResearchMetadata

_MARKER = "zebra-marker"
_SAID = f"{_MARKER} I think it is about 4"


class BadRequestError(Exception):
    """A provider error carrying the marker."""


def _fails(*args: Any, **kwargs: Any) -> Any:
    raise BadRequestError(f"400 invalid input: {_SAID}")


def _answers(content: dict[str, Any]) -> MagicMock:
    response = MagicMock()
    response.choices[0].message.content = json.dumps(content)
    return response


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    fake = MagicMock()
    fake.chat.completions.create.side_effect = _fails
    monkeypatch.setattr(mai, "_client", lambda: fake)
    return fake


def _snippet() -> BundleSnippet:
    return BundleSnippet(
        id="1",
        type="text",
        page=1,
        section_path="Section 1",
        text="an excerpt",
        figure_id=None,
        why="retrieval rank",
        source_path="source.pdf",
        doc_title="Source",
        doc_short="Source",
        citation_marker="[Source, p. 1]",
    )


@pytest.mark.parametrize(
    ("call", "event"),
    [
        (lambda: mai.check_question_relevance(_SAID, subject="Physics"), "relevance guard"),
        (
            lambda: mai._score_and_answer_snippet(_SAID, _snippet(), 0.5, "pressure"),
            "score+answer",
        ),
        (lambda: mai.extract_keywords(_SAID, subject="Physics"), "Keyword extraction LLM"),
        (lambda: mai.filter_keywords_by_subject(_SAID, subject="Physics"), "generate step"),
        (
            lambda: mai.filter_general_terms(
                [{"term": "pressure", "relevance": 1.0}], subject="Physics"
            ),
            "General term filter",
        ),
        (
            lambda: mai.propose_synonyms(["pressure"], {"q": _SAID}, subject="Physics"),
            "Synonym proposal",
        ),
        (
            lambda: mai.extract_and_filter_keywords(_SAID, subject="Physics"),
            "extraction+filtering",
        ),
    ],
    ids=["relevance", "score", "keywords", "generate", "general", "synonyms", "merged"],
)
def test_a_failed_call_logs_the_class_only(
    client: MagicMock,
    caplog: pytest.LogCaptureFixture,
    call: Callable[[], Any],
    event: str,
) -> None:
    caplog.set_level(logging.DEBUG)

    call()

    assert _MARKER not in caplog.text
    (record,) = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert event in record.getMessage()
    assert "BadRequestError" in record.getMessage()
    assert re.search(r"test_main_ai_error_logging\.py:\d+ _fails", record.getMessage())


@pytest.mark.parametrize(
    "call",
    [
        lambda: mai._clamp_0_1(_SAID),
        lambda: mai._importance_from_snippet(MagicMock(final_score={"importance": _SAID})),
    ],
    ids=["score", "importance"],
)
def test_an_unreadable_model_number_is_not_quoted(
    caplog: pytest.LogCaptureFixture, call: Callable[[], Any]
) -> None:
    caplog.set_level(logging.DEBUG)

    call()

    assert "conversion failed: str" in caplog.text
    assert _MARKER not in caplog.text


def test_a_failed_ranking_call_logs_the_class_only(
    client: MagicMock, caplog: pytest.LogCaptureFixture
) -> None:
    client.chat.completions.create.side_effect = [
        _answers({"terms": ["pressure"]}),
        BadRequestError(_SAID),
    ]
    caplog.set_level(logging.DEBUG)

    assert mai.filter_keywords_by_subject(_SAID, subject="Physics") == []
    assert _MARKER not in caplog.text
    assert "(rank step): BadRequestError" in caplog.text


def test_a_scoring_worker_that_raises_logs_the_class_only(
    client: MagicMock, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(mai, "_score_and_answer_snippet", _fails)
    bundle = ResearchBundle(snippets=[_snippet()], metadata=ResearchMetadata(question=_SAID))
    caplog.set_level(logging.DEBUG)

    mai._prepare_solve_prompt(ParsedTask(problem_type="conceptual"), bundle, subject="Physics")

    records = [r for r in caplog.records if r.levelno == logging.ERROR]
    (message,) = [r.getMessage() for r in records]
    assert message.startswith("Parallel snippet processing failed: BadRequestError at=")
    assert re.search(r"test_main_ai_error_logging\.py:\d+ _fails", message)
    assert records[0].exc_info is None
    assert _MARKER not in caplog.text
