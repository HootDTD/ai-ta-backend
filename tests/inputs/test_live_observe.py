from __future__ import annotations

import json
import logging
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

import server
from config import models
from inputs.limiter import SlidingWindow
from inputs.live import limits
from tests.inputs.contract import FIXTURES, load_fixture
from tests.inputs.identity import (
    OUTSIDER,
    STUDENT,
    assert_off_the_event_loop,
    assert_refused,
    bearer,
)
from tests.inputs.model_client import ModelClient, install
from tests.inputs.pipeline import events

SECRET = "zebra-quartz-4417"
BOARD = load_fixture("live.board-request.json")
SPEECH_ONLY = load_fixture("live.speech-only-request.json")
REACTION = load_fixture("live.reaction.json")
HINT = {"action": "hint", "text": REACTION["text"], "target": REACTION["target"]}
ACKNOWLEDGE = {**HINT, "action": "acknowledge"}
QUIET = {"action": "quiet", "text": "", "target": None}
FAILED = ("error", {"seq": BOARD["seq"], "code": "observation_failed"})
client = TestClient(server.app)


@pytest.fixture(autouse=True)
def _live(identity: None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(limits, "observation_window", SlidingWindow(60, 600, clock=lambda: 0))


@pytest.fixture(autouse=True)
def observer(monkeypatch: pytest.MonkeyPatch) -> ModelClient:
    return install(monkeypatch, lambda _: QUIET)


def send(body: dict[str, Any] = BOARD, user: str = STUDENT) -> httpx.Response:
    return client.post("/live/observe", json=body, headers=bearer(user))


def event(body: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    [only] = events(send(body))
    return only


def payload_sent(observer: ModelClient) -> dict[str, Any]:
    [request] = observer.sent
    content = request["messages"][1]["content"]
    payload: dict[str, Any] = json.loads(
        content if isinstance(content, str) else content[0]["text"]
    )
    return payload


def test_a_hint_streams_the_transcript_the_client_expects(observer: ModelClient) -> None:
    observer.reply = lambda _: HINT
    response = send(BOARD)
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["Cache-Control"] == "no-store"
    assert response.text == (FIXTURES / "live.hint.sse").read_text(encoding="utf-8")
    assert events(response) == [("reaction", REACTION)]


def test_quiet_streams_the_transcript_the_client_expects() -> None:
    assert send(SPEECH_ONLY).text == (FIXTURES / "live.quiet.sse").read_text(encoding="utf-8")


def test_a_plain_pause_allows_an_acknowledgement(observer: ModelClient) -> None:
    observer.reply = lambda _: ACKNOWLEDGE
    assert event({**BOARD, "impasse": False}) == ("reaction", {**REACTION, "kind": "acknowledge"})


@pytest.mark.parametrize(
    ("asked", "impasse", "expected"),
    [
        (False, False, ("quiet", {"seq": 7})),
        (False, True, ("reaction", REACTION)),
        (True, False, ("reaction", REACTION)),
        (True, True, ("reaction", REACTION)),
    ],
)
def test_a_hint_needs_an_impasse_or_a_question(
    observer: ModelClient, asked: bool, impasse: bool, expected: tuple[str, dict[str, Any]]
) -> None:
    observer.reply = lambda _: HINT
    assert event({**BOARD, "asked": asked, "impasse": impasse}) == expected


def test_asking_never_ends_in_quiet(observer: ModelClient) -> None:
    assert event({**BOARD, "asked": True}) == FAILED
    schema = observer.sent[0]["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["action"]["enum"] == ["acknowledge", "hint"]


def test_one_pinned_call_without_retries(observer: ModelClient) -> None:
    send()
    [request] = observer.sent
    model, _, _, timeout_s = models.STAGE_CALLS["live_observer"]
    assert (request["model"], request["timeout"]) == (model, timeout_s)
    assert observer.retries == [0]


def test_the_board_image_and_the_situation_are_sent(observer: ModelClient) -> None:
    send()
    image = observer.sent[0]["messages"][1]["content"][1:]
    url = BOARD["work"]["sketch"]["data_url"]
    assert image == [{"type": "image_url", "image_url": {"url": url}}]
    payload = payload_sent(observer)
    assert payload["situation"] == "stuck"
    assert '[00:01-00:05] SAID "water enters here"' in payload["timeline"]
    assert payload["already_told"] == BOARD["recent_reactions"]
    assert [item["id"] for item in payload["ink"]] == ["k1", "k2", "k3"]


def test_speech_alone_is_observed_without_an_image(observer: ModelClient) -> None:
    assert event(SPEECH_ONLY)[0] == "quiet"
    assert isinstance(observer.sent[0]["messages"][1]["content"], str)
    assert payload_sent(observer)["situation"] == "pause"


def test_only_the_last_minute_is_described(observer: ModelClient) -> None:
    speech = [
        {"id": "s1", "t0": 0, "t1": 9_999, "text": "an old remark"},
        {"id": "s2", "t0": 5_000, "t1": 10_000, "text": "a recent remark"},
    ]
    arrow = BOARD["work"]["ink"][2]
    ink = [
        {**arrow, "id": "old", "t0": 0, "t1": 1_000},
        {**arrow, "id": "erased", "t0": 0, "t1": 1_000, "removed_at": 70_000},
        {**arrow, "id": "new", "t0": 60_000, "t1": 61_000},
    ]
    send({**BOARD, "work": {**BOARD["work"], "speech": speech, "ink": ink}})
    payload = payload_sent(observer)
    timeline = "\n".join(payload["timeline"])
    assert "a recent remark" in timeline
    assert "an old remark" not in timeline
    assert "[01:10] ERASED arrow (blue)" in timeline
    assert [item["id"] for item in payload["ink"]] == ["new"]


@pytest.mark.parametrize("target", ["k4", "k9"], ids=["erased", "unknown"])
def test_a_target_that_is_not_on_the_board_is_dropped(observer: ModelClient, target: str) -> None:
    observer.reply = lambda _: {**HINT, "target": target}
    assert event(BOARD) == ("reaction", {**REACTION, "target": None})


def test_the_prompt_forbids_course_facts_solutions_and_citations(observer: ModelClient) -> None:
    send()
    system = observer.sent[0]["messages"][0]["content"]
    assert "Never state a course fact" in system
    assert "Never give a solution" in system
    assert "Never cite or name a source" in system


def test_refuses_a_caller_who_is_not_signed_in(observer: ModelClient) -> None:
    assert client.post("/live/observe", json=BOARD).status_code == 401
    assert send(user="expired").status_code == 401
    assert observer.sent == []


def test_refuses_a_student_outside_the_course(observer: ModelClient) -> None:
    assert_refused(send(user=OUTSIDER), 403, "Forbidden for this course")
    assert_refused(send({**BOARD, "search_space_id": 7}), 403, "Forbidden for this course")
    assert observer.sent == []


def test_limits_each_student_to_60(observer: ModelClient) -> None:
    assert [send({**SPEECH_ONLY, "seq": seq}).status_code for seq in range(60)] == [200] * 60
    assert_refused(send(SPEECH_ONLY), 429, "rate_limited")
    assert len(observer.sent) == 60
    assert send(SPEECH_ONLY, user="another-student").status_code == 200


def test_a_body_is_refused_from_its_first_byte_over_the_limit(observer: ModelClient) -> None:
    body = json.dumps(SPEECH_ONLY).encode()
    headers = {**bearer(STUDENT), "Content-Type": "application/json"}
    largest = body.ljust(4_000_000)
    assert client.post("/live/observe", content=largest, headers=headers).status_code == 200
    refused = client.post("/live/observe", content=largest + b" ", headers=headers)
    assert_refused(refused, 413, "body_too_large")
    assert len(observer.sent) == 1


async def test_an_oversized_body_is_not_read_to_its_end() -> None:
    chunks_read = 0
    statuses = []

    async def receive() -> Message:
        nonlocal chunks_read
        chunks_read += 1
        assert chunks_read < 10
        return {"type": "http.request", "body": b" " * 1_000_000, "more_body": True}

    async def send(message: Message) -> None:
        statuses.append(message.get("status"))

    scope = {
        "type": "http",
        "method": "POST",
        "path": "/live/observe",
        "query_string": b"",
        "headers": [],
    }
    await server.app(scope, receive, send)
    assert (statuses[0], chunks_read) == (413, 5)


def test_the_model_call_does_not_block_the_event_loop(observer: ModelClient) -> None:
    def reply(_: dict[str, Any]) -> dict[str, Any]:
        assert_off_the_event_loop()
        return HINT

    observer.reply = reply
    assert event(BOARD) == ("reaction", REACTION)


def _provider_failure(_: dict[str, Any]) -> dict[str, Any]:
    raise RuntimeError(SECRET)


@pytest.mark.parametrize(
    ("reply", "kind"),
    [(_provider_failure, "transport"), (lambda _: {**HINT, "action": SECRET}, "schema_mismatch")],
)
def test_a_failed_call_is_an_error_event_without_content(
    observer: ModelClient, caplog: pytest.LogCaptureFixture, reply: Any, kind: str
) -> None:
    observer.reply = reply
    assert event(BOARD) == FAILED
    assert f"Observing the work failed: error=StructuredLLMError kind={kind}" in caplog.text
    assert SECRET not in caplog.text


def test_no_content_is_logged_or_echoed(
    observer: ModelClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    observer.reply = lambda _: {**HINT, "text": f"reply {SECRET}"}
    said = {**SPEECH_ONLY["work"]["speech"][0], "text": f"said {SECRET}"}
    body = {**BOARD, "work": {**BOARD["work"], "speech": [said]}, "recent_reactions": [SECRET]}
    assert event(body)[0] == "reaction"
    refused = send({**body, "asked": SECRET})
    assert refused.status_code == 422
    assert SECRET not in refused.text
    for private in (SECRET, STUDENT, "data:image"):
        assert private not in caplog.text
