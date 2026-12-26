from __future__ import annotations

from typing import Any

import httpx
import pytest
import respx

from config import models
from inputs.speech.secret import CLIENT_SECRETS_URL
from scripts import check_input_models
from tests.inputs.model_client import READING, install


@pytest.fixture(autouse=True)
def _no_env_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(check_input_models, "load_dotenv", lambda _: None)


@pytest.fixture(autouse=True)
def client_secrets(respx_mock: respx.MockRouter) -> respx.Route:
    return respx_mock.post(CLIENT_SECRETS_URL).respond(json={"value": "ek_1", "expires_at": 60})


def _reply(request: dict[str, Any]) -> dict[str, Any]:
    if "messages" not in request:
        return {"steps": "v2 > v1"}
    if request["response_format"]["json_schema"]["name"] == "observation":
        return {"action": "hint", "text": "Where does it speed up?", "target": None}
    return READING


@pytest.mark.respx(assert_all_called=False)
def test_refuses_to_run_without_a_key(
    monkeypatch: pytest.MonkeyPatch, client_secrets: respx.Route
) -> None:
    client = install(monkeypatch, _reply)
    monkeypatch.setenv("OPENAI_API_KEY", "")
    with pytest.raises(SystemExit, match="OPENAI_API_KEY is not set"):
        check_input_models.main()
    assert client.sent == []
    assert not client_secrets.called


def test_makes_every_call_the_inputs_make(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    client = install(monkeypatch, _reply)

    check_input_models.main()

    assert capsys.readouterr().out.splitlines() == [
        "ok work_reader",
        "ok live_observer",
        "ok solver with a sketch",
        "ok transcription session",
    ]
    assert [request["model"] for request in client.sent] == [
        models.STAGE_CALLS["work_reader"][0],
        models.STAGE_CALLS["live_observer"][0],
        models.MAIN_MODEL,
    ]
    assert all("data:image/png;base64," in str(request) for request in client.sent)


def test_a_refused_call_fails_the_run_and_the_others_still_run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    client_secrets: respx.Route,
) -> None:
    def reply(request: dict[str, Any]) -> dict[str, Any]:
        if request["model"] == models.MAIN_MODEL:
            raise RuntimeError("images are not supported")
        return _reply(request)

    install(monkeypatch, reply)
    client_secrets.mock(return_value=httpx.Response(401))
    with pytest.raises(SystemExit, match="2 of 4 checks failed"):
        check_input_models.main()
    lines = capsys.readouterr().out.splitlines()
    assert lines[2] == "FAILED solver with a sketch: RuntimeError('images are not supported')"
    assert lines[3].startswith("FAILED transcription session: HTTPStatusError(")
    assert len(lines) == 4
