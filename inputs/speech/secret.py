from __future__ import annotations

import os
from typing import Any

import httpx

CLIENT_SECRETS_URL = "https://api.openai.com/v1/realtime/client_secrets"
SECRET_TTL_S = 60
TRANSCRIPTION_SESSION = {
    "type": "transcription",
    "audio": {
        "input": {
            "format": {"type": "audio/pcm", "rate": 24000},
            "noise_reduction": None,
            "transcription": {"model": "gpt-live-transcribe", "languages": ["en"]},
            "turn_detection": None,
        }
    },
}


def _speech_key() -> str:
    return os.getenv("OPENAI_SPEECH_API_KEY") or os.getenv("OPENAI_API_KEY") or ""


def speech_available() -> bool:
    return bool(_speech_key())


def mint_transcription_secret(safety_id: str) -> dict[str, Any]:
    response = httpx.post(
        CLIENT_SECRETS_URL,
        headers={
            "Authorization": f"Bearer {_speech_key()}",
            "OpenAI-Safety-Identifier": safety_id,
        },
        json={
            "expires_after": {"anchor": "created_at", "seconds": SECRET_TTL_S},
            "session": TRANSCRIPTION_SESSION,
        },
        timeout=10,
    )
    response.raise_for_status()
    secret = response.json()
    return {"token": secret["value"], "expires_at": secret["expires_at"]}
