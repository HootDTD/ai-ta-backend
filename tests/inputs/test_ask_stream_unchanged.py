"""Typed and photo questions send the solver what they sent before the inputs existed."""

from __future__ import annotations

import json
from typing import Any

import pytest

import server
from ai.main_ai import _build_solution_from_data
from ai.prompts import tutor_prompt
from config import models
from tests.inputs.contract import load_fixture
from tests.inputs.pipeline import ANSWER, MARKER, MEMORY, Pipeline, events, names

TYPED = load_fixture("ask.typed.json")
PHOTO = load_fixture("ask.photo-only.json")
FOLLOW_UP = f"{MEMORY}\n\nCurrent question:\n{TYPED['question']}"
STAGES = ["retrieving", "analyzing", "token", "formatting", "answer"]
PAYLOAD = (
    'Task: {{"problem_type": {quoted}, "asked_outputs": ["answer"], '
    '"asked_output_keys": ["answer"], "knowns": {{}}, "constraints": [], "figure_refs": []}}\n'
    "Question: {query}\n"
    'SourceExcerpts (sorted high->low relevance): [{{"marker": "[Textbook, p. 112]", '
    '"page": 112, "relevance_score": 0.9, "section": "4.2", '
    '"text": "Along a streamline the pressure falls where the speed rises."}}]\n'
    "Return JSON with keys: not_relevant, steps, final_answers, equations_used, assumptions.\n"
    "- not_relevant: boolean — true if the question is outside the course scope, false "
    "otherwise.\n"
    "- steps: a SINGLE Markdown-formatted string (NOT an array). Follow the tutor system prompt "
    "to determine which sections to include: for new questions use all three sections "
    "(## Answer, ## Key Takeaway, ## Check Your Understanding); for CYU responses follow "
    "the CYU RESPONSE RULES (brief affirmation if correct, corrective feedback + new CYU if "
    "incorrect). Use LaTeX math ($...$ inline, $$...$$ display). Follow the LENGTH RULES in the "
    "system prompt to size the response to the question type. No long paragraphs.\n"
    "- final_answers: MUST be an empty object {{}} because you are not computing results.\n"
    "- equations_used: list of symbolic equations (variables/constants only, no numbers "
    "substituted).\n"
    "- assumptions: list of textual assumptions or conditions.\n"
    "Do NOT include any code field; do NOT run or describe executable code."
)


@pytest.mark.parametrize(
    ("body", "memory", "query", "stages"),
    [
        (TYPED, "", TYPED["question"], STAGES),
        (TYPED, MEMORY, FOLLOW_UP, STAGES),
        (PHOTO, "", "nozzle pressure", ["vision", *STAGES]),
    ],
    ids=["typed", "typed follow-up", "photo"],
)
def test_the_solver_request_is_unchanged(
    pipeline: Pipeline,
    monkeypatch: pytest.MonkeyPatch,
    body: dict[str, Any],
    memory: str,
    query: str,
    stages: list[str],
) -> None:
    for name in ("PROMPT_CACHE_KEY", "OPENAI_SERVICE_TIER", "MAIN_VERBOSITY"):
        monkeypatch.delenv(name, raising=False)
    pipeline.memory = memory

    assert names(pipeline.post(body)) == stages

    [request] = pipeline.solver_requests
    assert request.pop("input") == PAYLOAD.format(quoted=json.dumps(query), query=query)
    assert request == {
        "model": models.MAIN_MODEL,
        "instructions": tutor_prompt(),
        "text": {"format": {"type": "json_object"}},
        "stream": True,
        "reasoning": {"effort": models.MAIN_REASONING_EFFORT, "summary": "auto"},
        "prompt_cache_key": f"aita-solver:{models.MAIN_MODEL}",
    }
    [turn] = pipeline.stored
    assert turn["user_content"] == (body["question"] or query)
    assert pipeline.queries == [query]
    assert [routed["question"] for routed in pipeline.routed] == [body["question"]]


def test_a_failed_typed_turn_keeps_its_error_payload(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**_: Any) -> None:
        raise RuntimeError("no course")

    monkeypatch.setattr(server, "_ask_pgvector", fail)
    assert events(pipeline.post(TYPED))[-1] == ("error", {"message": "[error] no course"})
    assert pipeline.assistant_turns[0]["assistant_content"] == "[error] no course"


def test_a_typed_turn_still_falls_back_to_the_blocking_solve(
    pipeline: Pipeline, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(server, "solve_with_bundle_stream", lambda *_, **__: iter(()))
    solution = _build_solution_from_data(ANSWER)
    monkeypatch.setattr(server, "solve_with_bundle", lambda *_, **__: solution)
    [*_, (event, answer)] = events(pipeline.post(TYPED))
    assert event == "answer"
    assert MARKER in answer["answer"]


def test_an_empty_question_is_still_refused(pipeline: Pipeline) -> None:
    response = pipeline.post(load_fixture("ask.nothing-asked.json"))
    assert (response.status_code, response.json()) == (
        400,
        {"detail": "Provide a question or image attachments"},
    )
