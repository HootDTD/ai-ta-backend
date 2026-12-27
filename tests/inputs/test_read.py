from __future__ import annotations

import json
import threading
from typing import Any

import pytest

from apollo.agent.structured_llm import error_label
from config import models
from inputs.work.fuse import fuse
from inputs.work.prompts import READING_PROMPT
from inputs.work.read import UnreadableWorkError, read_work
from inputs.work.reading import Reading
from inputs.work.schema import WorkIn
from tests.inputs.contract import load_fixture
from tests.inputs.model_client import READING, install

WORK = WorkIn.model_validate(load_fixture("ask.work-turn.json")["work"])
SPEECH_ONLY = WorkIn.model_validate(load_fixture("ask.speech-only.json")["work"])
PHOTO = load_fixture("ask.work-turn.json")["attachments"][0]["data_url"]


async def test_the_model_sees_the_images_the_timeline_and_the_colour_names(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = install(monkeypatch, lambda _: READING)

    reading = await read_work(WORK, [PHOTO], fuse(WORK))

    assert reading == Reading.model_validate(READING)
    [request] = client.sent
    assert request["model"] == models.STAGE_CALLS["work_reader"][0]
    system, user = request["messages"]
    assert system["content"] == READING_PROMPT
    text, *images = user["content"]
    assert json.loads(text["text"]) == {
        "ink_colours": ["ink", "blue", "amber"],
        "timeline": fuse(WORK),
    }
    assert WORK.sketch is not None
    assert [image["image_url"]["url"] for image in images] == [WORK.sketch.data_url, PHOTO]
    assert client.retries == [1]


async def test_speech_alone_is_read_without_an_image(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, lambda _: READING)

    await read_work(SPEECH_ONLY, [], fuse(SPEECH_ONLY))

    assert json.loads(client.sent[0]["messages"][1]["content"])["ink_colours"] == []


async def test_the_event_loop_is_free_while_the_work_is_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    threads: list[int] = []

    def reply(_: dict[str, Any]) -> dict[str, Any]:
        threads.append(threading.get_ident())
        return READING

    install(monkeypatch, reply)
    await read_work(WORK, [], fuse(WORK))
    assert threads != [threading.get_ident()]


def _provider_failure(_: dict[str, Any]) -> dict[str, Any]:
    raise RuntimeError("zebra-quartz-4417")


@pytest.mark.parametrize(
    ("reply", "kind"),
    [
        (lambda _: {**READING, "readable": False}, "none"),
        (lambda _: {"summary": "zebra-quartz-4417"}, "schema_mismatch"),
        (_provider_failure, "transport"),
    ],
    ids=["unreadable", "unusable", "provider failure"],
)
async def test_work_that_cannot_be_read_raises_without_quoting_it(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, reply: Any, kind: str
) -> None:
    install(monkeypatch, reply)
    with pytest.raises(UnreadableWorkError) as raised:
        await read_work(WORK, [], fuse(WORK))
    assert error_label(raised.value) == ("UnreadableWorkError", kind)
    assert "zebra-quartz-4417" not in str(raised.value) + caplog.text


async def test_a_failed_call_is_told_from_work_nobody_could_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = install(monkeypatch, lambda _: {**READING, "readable": False})
    with pytest.raises(UnreadableWorkError) as unreadable:
        await read_work(WORK, [], fuse(WORK), system="typed")
    assert not unreadable.value.call_failed
    assert client.sent[0]["messages"][0]["content"] == "typed"

    client.reply = _provider_failure
    with pytest.raises(UnreadableWorkError) as failed:
        await read_work(WORK, [], fuse(WORK))
    assert failed.value.call_failed
