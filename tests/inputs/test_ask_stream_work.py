from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any
from unittest.mock import Mock

import pytest

import server
from inputs.work import turn as work_turn
from inputs.work.context import tutor_hint
from inputs.work.fuse import fuse
from inputs.work.prompts import TUTOR_PROMPT
from inputs.work.reading import Reading
from inputs.work.schema import WorkIn
from tests.inputs.contract import FIXTURES, load_fixture
from tests.inputs.model_client import READING, ModelClient, install
from tests.inputs.pipeline import ANSWER, MARKER, MEMORY, Pipeline, events, names, parse_events

SECRET = "zebra-quartz-4417"
BODY = load_fixture("ask.work-turn.json")
WORK = BODY["work"]
SKETCH = WORK["sketch"]["data_url"]
PHOTO = BODY["attachments"][0]
INTERPRETATION = load_fixture("event.interpretation.json")
PIPELINE_FAILED = {
    "code": "pipeline_failed",
    "message": "[error] Hoot could not finish this answer.",
}
STAGES = [
    "understanding",
    "interpretation",
    "retrieving",
    "analyzing",
    "token",
    "formatting",
    "answer",
]


@pytest.fixture
def reader(pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch) -> ModelClient:
    def reply(_: dict[str, Any]) -> dict[str, Any]:
        pipeline.steps.append("read")
        return READING

    monkeypatch.setattr(server, "_load_memory_and_append_work_turn", pipeline.store_work)
    return install(monkeypatch, reply)


def hint_of(pipeline: Pipeline) -> dict[str, Any]:
    text = pipeline.solver_requests[-1]["input"][0]["content"][0]["text"]
    return json.loads(text.split("\nHint: ", 1)[1])


def images_of(pipeline: Pipeline) -> list[str]:
    [message] = pipeline.solver_requests[-1]["input"]
    return [part["image_url"] for part in message["content"] if part["type"] == "input_image"]


@pytest.mark.parametrize("saved", [True, False])
def test_the_work_is_read_then_stored_then_answered(
    pipeline: Pipeline, reader: ModelClient, saved: bool
) -> None:
    pipeline.saved = saved
    response = pipeline.post(BODY)
    assert names(response) == STAGES
    assert events(response)[0] == ("status", load_fixture("event.status.json"))
    assert events(response)[1] == ("interpretation", {**INTERPRETATION, "saved": saved})
    assert pipeline.steps == ["read", "store"]
    [stored] = pipeline.stored
    assert stored["user_content"] == BODY["question"]
    assert stored["work_turn"].reading == Reading.model_validate(READING)
    assert pipeline.assistant_turns[0]["assistant_content"] == events(response)[-1][1]["answer"]


def _shape(parsed: list[tuple[str, dict[str, Any]]]) -> list[tuple[str, str | None, set[str]]]:
    return [(event, data.get("stage"), set(data)) for event, data in parsed if event != "token"]


@pytest.mark.parametrize(
    ("body", "readable", "transcript"),
    [
        (BODY, True, "steps.work-turn.sse"),
        (BODY, False, "steps.sketch-unreadable.sse"),
        (load_fixture("ask.typed.json"), True, "steps.no-interpretation.sse"),
    ],
)
def test_streams_the_events_the_client_expects(
    pipeline: Pipeline, reader: ModelClient, body: dict[str, Any], readable: bool, transcript: str
) -> None:
    reader.reply = lambda _: {**READING, "readable": readable}
    streamed = events(pipeline.post(body))
    expected = parse_events((FIXTURES / transcript).read_text(encoding="utf-8"))
    assert _shape(streamed) == _shape(expected)


def test_the_answer_has_the_fields_the_client_expects(
    pipeline: Pipeline, reader: ModelClient
) -> None:
    answer = events(pipeline.post(BODY))[-1][1]
    expected = load_fixture("event.answer.json")
    assert set(answer) == set(expected)
    assert set(answer["citations"][0]) >= set(expected["citations"][0])


def test_the_solver_gets_the_work_beside_the_usual_payload(
    pipeline: Pipeline, reader: ModelClient
) -> None:
    pipeline.memory = MEMORY
    question = "water speeds up ".ljust(960, "x") + " Is the pressure higher at the end?"
    pipeline.post({**BODY, "question": question})

    query = f"{question[:300]} Bernoulli nozzle flow"
    assert pipeline.queries == [query]
    assert [(turn["question"], turn["has_attachments"]) for turn in pipeline.routed] == [
        (query, True)
    ]
    [request] = pipeline.solver_requests
    assert request["instructions"] == TUTOR_PROMPT
    text = request["input"][0]["content"][0]["text"]
    assert f"\nQuestion: {query}\nSourceExcerpts" in text
    assert MARKER in text
    assert "- not_relevant: boolean" in text
    assert images_of(pipeline) == [SKETCH, PHOTO["data_url"]]
    assert hint_of(pipeline) == json.loads(
        tutor_hint(
            question=question,
            memory_context=MEMORY,
            fused_lines=fuse(WorkIn.model_validate(WORK)),
            reading=Reading.model_validate(READING),
        )
    )


@pytest.mark.parametrize(
    ("name", "images"), [("ask.sketch-only.json", [SKETCH]), ("ask.speech-only.json", None)]
)
def test_an_empty_question_is_accepted_with_work(
    pipeline: Pipeline, reader: ModelClient, name: str, images: list[str] | None
) -> None:
    assert names(pipeline.post(load_fixture(name))) == STAGES
    assert pipeline.stored[0]["user_content"] == "[sketched question]"
    assert pipeline.queries == ["Bernoulli nozzle flow"]
    if images:
        assert images_of(pipeline) == images
    else:
        assert '"earlier_conversation"' in pipeline.solver_requests[0]["input"]


def test_a_confirmed_reading_is_used_without_reading_again(
    pipeline: Pipeline, reader: ModelClient
) -> None:
    response = pipeline.post(load_fixture("ask.confirmed-reading.json"))
    confirmed = load_fixture("ask.confirmed-reading.json")["work"]["confirmed_reading"]
    assert reader.sent == []
    interpretation = events(response)[1][1]
    assert [line["text"] for line in interpretation["lines"]] == confirmed["lines"]
    assert hint_of(pipeline)["reading"]["diagram"] == confirmed["diagram"]


@pytest.mark.parametrize("reply", [{**READING, "readable": False}, {"summary": SECRET}])
def test_work_that_cannot_be_read_is_neither_stored_nor_answered(
    pipeline: Pipeline,
    reader: ModelClient,
    caplog: pytest.LogCaptureFixture,
    reply: dict[str, Any],
) -> None:
    reader.reply = lambda _: reply
    response = pipeline.post(BODY)
    assert events(response) == [
        ("status", load_fixture("event.status.json")),
        ("error", load_fixture("event.error.json")),
    ]
    assert (pipeline.stored, pipeline.assistant_turns, pipeline.queries) == ([], [], [])
    assert "Reading the work failed: error=UnreadableWorkError" in caplog.text
    assert SECRET not in response.text + caplog.text


@pytest.mark.parametrize(
    "data_url",
    [
        "https://example.com/a.png",
        "data:image/heic;base64,AAAA",
        "data:audio/webm;base64,GkXf",
        "data:image/png;base64,%%%",
    ],
)
def test_a_photo_the_models_cannot_be_shown_is_refused(
    pipeline: Pipeline, reader: ModelClient, data_url: str
) -> None:
    response = pipeline.post({**BODY, "attachments": [{**PHOTO, "data_url": data_url}]})
    message = "[error] An attached image could not be read."
    assert events(response)[1:] == [("error", {"code": "invalid_attachment", "message": message})]
    assert (reader.sent, pipeline.stored) == ([], [])


@pytest.mark.parametrize("solver_text", ["", "not json", '{"steps": " "}'])
def test_no_solution_fails_the_turn_without_a_blocking_solve(
    pipeline: Pipeline, reader: ModelClient, monkeypatch: pytest.MonkeyPatch, solver_text: str
) -> None:
    blocking = Mock()
    monkeypatch.setattr(server, "solve_with_bundle", blocking)
    pipeline.solver_text = solver_text
    assert events(pipeline.post(BODY))[-1] == ("error", PIPELINE_FAILED)
    blocking.assert_not_called()


def test_a_later_failure_sends_and_stores_the_same_fixed_text(
    pipeline: Pipeline,
    reader: ModelClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(server, "_ask_pgvector", Mock(side_effect=RuntimeError(SECRET)))
    response = pipeline.post(BODY)
    assert names(response)[1] == "interpretation"
    assert events(response)[-1] == ("error", PIPELINE_FAILED)
    [turn] = pipeline.assistant_turns
    assert turn["assistant_content"] == PIPELINE_FAILED["message"]
    assert SECRET not in response.text + caplog.text


@pytest.mark.parametrize(
    "error", [server.HTTPException(400, SECRET), RuntimeError(SECRET)], ids=["mismatch", "database"]
)
def test_a_turn_that_cannot_be_stored_is_not_answered(
    pipeline: Pipeline, reader: ModelClient, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    monkeypatch.setenv("DEBUG_HTTP_ERRORS", "1")
    monkeypatch.setattr(server, "_load_memory_and_append_work_turn", Mock(side_effect=error))
    assert events(pipeline.post(BODY))[1:] == [("error", PIPELINE_FAILED)]
    assert (pipeline.queries, pipeline.assistant_turns) == ([], [])


def test_an_unexpected_error_while_reading_ends_the_stream_with_an_error(
    pipeline: Pipeline, reader: ModelClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(work_turn, "fuse", Mock(side_effect=RuntimeError(SECRET)))
    assert events(pipeline.post(BODY))[1:] == [("error", PIPELINE_FAILED)]
    assert pipeline.stored == []


def test_off_topic_work_gets_the_scope_answer(pipeline: Pipeline, reader: ModelClient) -> None:
    pipeline.solver_text = json.dumps({**ANSWER, "steps": "", "not_relevant": True})
    assert events(pipeline.post(BODY))[-1][1] == {
        "answer": "This question is not relevant to the course scope.",
        "citations": [],
        "logs": [],
    }


def test_citation_markers_are_kept(pipeline: Pipeline, reader: ModelClient) -> None:
    pipeline.solver_text = json.dumps({**ANSWER, "steps": "Your arrow marks the inlet."})
    answer = events(pipeline.post(BODY))[-1][1]
    assert answer["answer"] == f"Your arrow marks the inlet. {MARKER}\n\nCitations: {MARKER}"
    assert [citation["page"] for citation in answer["citations"]] == [112]


def test_photos_are_shown_to_the_models_and_not_written_or_transcribed(
    pipeline: Pipeline, reader: ModelClient, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    speech = [{"id": "s1", "t0": 0, "t1": 1, "text": SECRET}]
    pipeline.post({**BODY, "question": SECRET, "work": {**WORK, "speech": speech}})
    assert SECRET in json.dumps(hint_of(pipeline)["timeline"])
    assert not (tmp_path / "uploads").exists()
    assert "transcribe" not in pipeline.steps
    assert SECRET not in caplog.text


def test_the_blocking_route_ignores_work(pipeline: Pipeline, reader: ModelClient) -> None:
    empty = pipeline.post({**BODY, "question": "", "attachments": []}, "/ask")
    assert empty.status_code == 400
    assert "work" not in server.AskRequest.model_fields
