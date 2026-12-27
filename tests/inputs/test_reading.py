from __future__ import annotations

from typing import Any

from inputs.work.reading import Reading, corrected_reading, retrieval_query
from inputs.work.schema import ConfirmedReading
from tests.inputs.contract import load_fixture
from tests.inputs.model_client import READING


def _objects(schema: dict[str, Any]) -> list[dict[str, Any]]:
    return [schema, *schema["$defs"].values()]


def test_the_schema_is_strict() -> None:
    for item in _objects(Reading.model_json_schema()):
        assert item["additionalProperties"] is False
        assert item["required"] == list(item["properties"])


def test_the_interpretation_is_the_event_without_saved() -> None:
    event = load_fixture("event.interpretation.json")
    del event["saved"]
    assert Reading.model_validate(READING).interpretation() == event


def test_a_corrected_reading_is_high_confidence() -> None:
    confirmed = ConfirmedReading(lines=["$p_2 < p_1$"], diagram=["A converging nozzle"])
    assert corrected_reading(confirmed).interpretation() == {
        "summary": "Corrected by you: A converging nozzle; $p_2 < p_1$",
        "lines": [{"text": "$p_2 < p_1$", "confidence": "high"}],
        "diagram": ["A converging nozzle"],
        "conflicts": [],
    }


def test_the_retrieval_query_is_the_start_of_the_question_and_the_topics() -> None:
    reading = Reading.model_validate(READING)
    question = "water speeds up ".ljust(960, "x")
    assert retrieval_query(question, reading) == f"{question[:300]} Bernoulli nozzle flow"
    assert retrieval_query("", reading) == "Bernoulli nozzle flow"


def test_without_topics_the_summary_is_searched() -> None:
    reading = corrected_reading(ConfirmedReading(lines=[], diagram=["A converging nozzle"]))
    assert retrieval_query("", reading) == "Corrected by you: A converging nozzle"
