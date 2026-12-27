from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import server
from config import models
from inputs.limiter import SlidingWindow
from inputs.work import limits
from inputs.work.fuse import fuse
from inputs.work.prompts import TYPED_READING_PROMPT
from inputs.work.reading import Reading
from inputs.work.schema import WorkIn
from tests.inputs.contract import load_fixture
from tests.inputs.identity import COURSE, OUTSIDER, STUDENT, assert_refused, bearer
from tests.inputs.model_client import READING, ModelClient, install

SECRET = "zebra-quartz-4417"
WORK = load_fixture("ask.sketch-only.json")["work"]
BODY = {"search_space_id": COURSE, "work": WORK}
client = TestClient(server.app)


@pytest.fixture(autouse=True)
def _reads(identity: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "read_window", SlidingWindow(30, 600, clock=lambda: 0))


@pytest.fixture(autouse=True)
def reader(monkeypatch: pytest.MonkeyPatch) -> ModelClient:
    return install(monkeypatch, lambda _: READING)


def send(body: dict[str, Any] = BODY, user: str = STUDENT) -> httpx.Response:
    return client.post("/work/read", json=body, headers=bearer(user))


def test_the_reading_comes_back_without_what_only_retrieval_uses() -> None:
    response = send()
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"
    assert response.json() == Reading.model_validate(READING).interpretation()
    assert set(response.json()) == {"summary", "lines", "diagram", "conflicts"}


def test_one_pinned_reading_call_told_to_write_maths_as_typed(reader: ModelClient) -> None:
    send()
    [request] = reader.sent
    assert request["model"] == models.STAGE_CALLS["work_reader"][0]
    system, user = request["messages"]
    assert system["content"] == TYPED_READING_PROMPT
    text, image = user["content"]
    work = WorkIn.model_validate(WORK)
    assert json.loads(text["text"])["timeline"] == fuse(work)
    assert image == {"type": "image_url", "image_url": {"url": WORK["sketch"]["data_url"]}}


def test_a_sketch_the_model_cannot_read_is_refused(reader: ModelClient) -> None:
    reader.reply = lambda _: {**READING, "readable": False}
    assert_refused(send(), 422, "sketch_unreadable")


def test_a_failed_call_is_not_reported_as_an_unreadable_sketch(
    reader: ModelClient, caplog: pytest.LogCaptureFixture
) -> None:
    def fail(_: dict[str, Any]) -> dict[str, Any]:
        raise RuntimeError(SECRET)

    reader.reply = fail
    with caplog.at_level(logging.ERROR, logger="inputs.work.routes"):
        response = send()
    assert_refused(response, 502, "reading_failed")
    [record] = [r for r in caplog.records if r.name == "inputs.work.routes"]
    assert SECRET not in record.getMessage()


def test_work_without_a_sketch_is_refused_before_any_call(reader: ModelClient) -> None:
    speech_only = load_fixture("ask.speech-only.json")["work"]
    response = send({**BODY, "work": speech_only})
    assert response.status_code == 422
    assert [error["type"] for error in response.json()["detail"]] == ["sketch_required"]
    assert "input" not in response.json()["detail"][0]
    assert reader.sent == []


def test_only_a_course_member_may_ask(reader: ModelClient) -> None:
    assert client.post("/work/read", json=BODY).status_code == 401
    assert_refused(send(user=OUTSIDER), 403, "Forbidden for this course")
    assert reader.sent == []


def test_reads_are_limited_per_student(
    monkeypatch: pytest.MonkeyPatch, reader: ModelClient
) -> None:
    monkeypatch.setattr(limits, "read_window", SlidingWindow(1, 600, clock=lambda: 0))
    assert send().status_code == 200
    assert_refused(send(), 429, "rate_limited")
    assert len(reader.sent) == 1


def test_a_body_over_the_cap_is_refused() -> None:
    response = client.post(
        "/work/read",
        content=b'{"search_space_id": 1, "padding": "' + b"a" * 4_000_001 + b'"}',
        headers={**bearer(STUDENT), "Content-Type": "application/json"},
    )
    assert_refused(response, 413, "body_too_large")
