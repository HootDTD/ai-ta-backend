from __future__ import annotations

from typing import Any

import pytest

from config import models
from scripts import check_input_models
from tests.inputs.model_client import READING, install


@pytest.fixture(autouse=True)
def _no_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_input_models, "load_dotenv", lambda _: None)


def _reply(request: dict[str, Any]) -> dict[str, Any]:
    if "messages" in request and request["response_format"]["json_schema"]["name"] == "reading":
        return READING
    return {"text": "v2 > v1"}


def test_refuses_to_run_without_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    client = install(monkeypatch, _reply)
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(SystemExit, match="OPENAI_API_KEY is not set"):
        check_input_models.main()
    assert client.sent == []


def test_sends_an_image_in_every_call_shape(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = install(monkeypatch, _reply)

    check_input_models.main()

    assert capsys.readouterr().out.splitlines() == [
        "ok work_reader",
        "ok live_observer",
        "ok solver with a sketch",
    ]
    assert [request["model"] for request in client.sent] == [
        models.STAGE_CALLS["work_reader"][0],
        models.STAGE_CALLS["live_observer"][0],
        models.MAIN_MODEL,
    ]
    assert all("data:image/png;base64," in str(request) for request in client.sent)


def test_a_refused_call_fails_the_run_and_the_others_still_run(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def reply(request: dict[str, Any]) -> dict[str, Any]:
        if request["model"] == models.MAIN_MODEL:
            raise RuntimeError("images are not supported")
        return _reply(request)

    install(monkeypatch, reply)
    with pytest.raises(SystemExit, match="1 of 3 checks failed"):
        check_input_models.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines[2] == "FAILED solver with a sketch: RuntimeError('images are not supported')"
    assert len(lines) == 3
