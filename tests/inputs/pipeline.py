"""``/ask/stream`` on the real solver code, with its services and the database replaced."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

import server
from ai import main_ai
from auth import AuthContext
from config.contracts import BundleSnippet, ParsedTask, ResearchBundle, ResearchMetadata

MARKER = "[Textbook, p. 112]"
EXCERPT = "Along a streamline the pressure falls where the speed rises."
MEMORY = "Recent conversation turns:\nUser: What is a nozzle?\nAssistant: A narrowing duct."
ANSWER = {
    "not_relevant": False,
    "steps": f"The pressure falls {MARKER}.",
    "final_answers": {},
    "equations_used": [],
    "assumptions": [],
}


def bundle_for(query: str) -> ResearchBundle:
    snippet = BundleSnippet(
        id="s1",
        type="text",
        page=112,
        section_path="4.2",
        text=EXCERPT,
        figure_id=None,
        why="hybrid",
        source_path="fluids.pdf",
        doc_title="Fluids",
        doc_short="Textbook",
        citation_marker=MARKER,
    )
    return ResearchBundle(
        metadata=ResearchMetadata(original_query=query),
        snippets=[snippet],
        allowed_markers=[MARKER],
    )


class ScriptedModels:
    """Retrieval, the solver and scoring of ``/ask/stream``, answered without a model."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, runtime_dir: Path) -> None:
        self.steps: list[str] = []
        self.queries: list[str] = []
        self.routed: list[dict[str, Any]] = []
        self.solver_requests: list[dict[str, Any]] = []
        self.solver_text = json.dumps(ANSWER)

        replaced: dict[str, Callable[..., Any]] = {
            "_prepare_router_context_sync": lambda **turn: self.routed.append(turn),
            "_ask_pgvector": self._retrieve,
            "parse_question": lambda text, **_: ParsedTask(text, ["answer"], ["answer"]),
            "vision_transcribe": self._transcribe,
            "extract_keywords": lambda _: "nozzle pressure",
        }
        for name, replacement in replaced.items():
            monkeypatch.setattr(server, name, replacement)
        client = SimpleNamespace(
            responses=SimpleNamespace(create=self._solve),
            chat=SimpleNamespace(completions=SimpleNamespace(create=self._score)),
        )
        monkeypatch.setattr(main_ai, "_client", lambda: client)
        for module in (server, main_ai):
            monkeypatch.setattr(module, "get_runtime_dir", lambda: runtime_dir)

    def _transcribe(self, _: list[str]) -> str:
        self.steps.append("transcribe")
        return "a nozzle"

    def _retrieve(self, *, q_effective: str, **_: Any) -> ResearchBundle:
        self.queries.append(q_effective)
        return bundle_for(q_effective)

    def _solve(self, **request: Any) -> Iterator[SimpleNamespace]:
        self.solver_requests.append(request)
        yield SimpleNamespace(type="response.output_text.delta", delta=self.solver_text)

    def _score(self, **_: Any) -> SimpleNamespace:
        message = SimpleNamespace(content='{"score": 0.9, "answer": "It falls."}')
        return SimpleNamespace(choices=[SimpleNamespace(message=message)])


class Pipeline(ScriptedModels):
    """``ScriptedModels`` with sign-in, the course and the chat store replaced too."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        super().__init__(monkeypatch, tmp_path)
        self.stored: list[dict[str, Any]] = []
        self.assistant_turns: list[dict[str, Any]] = []
        self.memory = ""
        self.saved = True
        self._http = TestClient(server.app)

        workspace = SimpleNamespace(
            class_name="Fluids", subject_name="Fluids", weight_overrides={}, materials=[]
        )
        replaced: dict[str, Callable[..., Any]] = {
            "_require_course_membership": lambda *_, **__: AuthContext("student", "token"),
            "_get_workspace_manager": lambda: SimpleNamespace(get=lambda _: workspace),
            "_get_teacher_storage": lambda: None,
            "_load_memory_and_append_user_turn": self._store,
            "_append_assistant_turn_and_refresh": lambda **turn: self.assistant_turns.append(turn),
        }
        for name, replacement in replaced.items():
            monkeypatch.setattr(server, name, replacement)

    def post(self, body: dict[str, Any], path: str = "/ask/stream") -> httpx.Response:
        return self._http.post(path, json=body)

    def _store(self, **turn: Any) -> str:
        self.steps.append("store")
        self.stored.append(turn)
        return self.memory

    def store_work(self, **turn: Any) -> tuple[str, bool]:
        return self._store(**turn), self.saved


def events(response: httpx.Response) -> list[tuple[str, dict[str, Any]]]:
    assert response.status_code == 200, response.text
    return parse_events(response.text)


def parse_events(stream: str) -> list[tuple[str, dict[str, Any]]]:
    parsed = []
    for block in stream.strip().split("\n\n"):
        event, data = block.split("\n", 1)
        parsed.append((event.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return parsed


def names(response: httpx.Response) -> list[str]:
    return [data.get("stage", event) for event, data in events(response)]
