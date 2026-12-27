from __future__ import annotations

import json
import logging

import pytest
import respx

from inputs.speech.secret import CLIENT_SECRETS_URL, mint_transcription_secret


@pytest.mark.parametrize(
    ("speech_key", "used"), [("sk-speech-7731", "sk-speech-7731"), ("", "sk-main-2209")]
)
def test_sends_exactly_the_allowed_configuration(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    respx_mock: respx.MockRouter,
    speech_key: str,
    used: str,
) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-main-2209")
    monkeypatch.setenv("OPENAI_SPEECH_API_KEY", speech_key)
    caplog.set_level(logging.DEBUG)
    route = respx_mock.post(CLIENT_SECRETS_URL).respond(
        json={"value": "ek_4417", "expires_at": 60, "session": {"id": "sess_1"}}
    )

    assert mint_transcription_secret("hashed") == {"token": "ek_4417", "expires_at": 60}

    request = route.calls.last.request
    assert request.headers["Authorization"] == f"Bearer {used}"
    assert request.headers["OpenAI-Safety-Identifier"] == "hashed"
    assert json.loads(request.content) == {
        "expires_after": {"anchor": "created_at", "seconds": 60},
        "session": {
            "type": "transcription",
            "audio": {
                "input": {
                    "format": {"type": "audio/pcm", "rate": 24000},
                    "noise_reduction": None,
                    "transcription": {"model": "gpt-live-transcribe", "languages": ["en"]},
                    "turn_detection": None,
                }
            },
        },
    }
    assert "ek_4417" not in caplog.text
    assert used not in caplog.text
