from __future__ import annotations

import json
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from apollo.agent import _llm
from tests.inputs.contract import load_fixture

READING = {
    **{
        key: value
        for key, value in load_fixture("event.interpretation.json").items()
        if key != "saved"
    },
    "topics": ["Bernoulli", "nozzle flow"],
    "readable": True,
}

Reply = Callable[[dict[str, Any]], dict[str, Any]]


class ModelClient:
    """Stands in for the ``openai`` client behind ``bounded_client``.

    ``reply`` gets the request of each call and returns the JSON the model answers with.
    """

    def __init__(self, reply: Reply) -> None:
        self.reply = reply
        self.sent: list[dict[str, Any]] = []
        self.retries: list[int] = []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._chat))
        self.responses = SimpleNamespace(create=self._respond)

    def with_options(self, *, max_retries: int) -> ModelClient:
        self.retries.append(max_retries)
        return self

    def _answer(self, request: dict[str, Any]) -> str:
        self.sent.append(request)
        return json.dumps(self.reply(request))

    def _chat(self, **request: Any) -> SimpleNamespace:
        message = SimpleNamespace(content=self._answer(request))
        return SimpleNamespace(
            choices=[SimpleNamespace(message=message, finish_reason="stop")], usage=None
        )

    def _respond(self, **request: Any) -> SimpleNamespace:
        return SimpleNamespace(output_text=self._answer(request))


def install(monkeypatch: pytest.MonkeyPatch, reply: Reply) -> ModelClient:
    client = ModelClient(reply)
    monkeypatch.setattr(_llm, "OpenAI", lambda **_: client)
    return client
