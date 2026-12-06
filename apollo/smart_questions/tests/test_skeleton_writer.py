import json
from types import SimpleNamespace

import pytest

from apollo.ontology import Edge, EdgeType, KGGraph, build_node
from apollo.overseer.jev_node_judge import TurnNodeCell
from apollo.schemas.problem import Problem
from apollo.smart_questions import skeleton_writer as writer
from apollo.smart_questions import unified

JUDGE = "apollo.overseer.jev_node_judge.judge_transcript"


def graph():
    return KGGraph(
        nodes=[
            build_node(
                node_type="condition",
                node_id=f"private_{i}",
                attempt_id=42,
                source="reference",
                content={
                    "applies_when": f"Secret proposition number {i}",
                    "label": f"Secret label {i}",
                },
            )
            for i in range(3)
        ],
        edges=[
            Edge(
                edge_type=EdgeType.DEPENDS_ON,
                from_node_id="private_0",
                to_node_id="private_1",
                attempt_id=42,
            )
        ],
    )


def public_problem():
    return SimpleNamespace(
        problem_text="Public problem?",
        payload_extra={"skeleton": {"categories": {"private_0": "kind of consideration"}}},
    )


def args():
    return dict(
        graph=graph(),
        tally=[unified.TallyState("private_0", "private label", "missing", times_asked=1)],
        updates=[
            unified.TallyUpdate("private_0", "tentative", unified.EvidenceQuote(0, "New thought"))
        ],
        askable_ids=["private_0", "private_1"],
        problem=public_problem(),
    )


class Client:
    def __init__(self, outputs):
        self.outputs = iter(outputs)
        self.calls = []
        self.chat = SimpleNamespace(completions=self)

    def create(self, **kwargs):
        self.calls.append(kwargs)
        output = next(self.outputs)
        if callable(output):
            output = output(json.loads(kwargs["messages"][1]["content"]))
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=output))])


def valid(payload):
    return json.dumps(
        dict(
            target_node_id=payload["skeleton"]["candidate_node_ids"][-1],
            question="How did you decide that?",
        )
    )


def fake_jev(monkeypatch, per_turn):
    """``per_turn``: one ``{node_id: label}`` mapping per student turn."""

    async def judge(reference_graph, transcript, **_kwargs):
        students = [content for role, content in transcript if role == "student"]
        cells = [
            TurnNodeCell(i, node_id, label, {}, 0.9, 1.0)
            for i in range(len(students))
            for node_id, label in per_turn[min(i, len(per_turn) - 1)].items()
        ]
        return SimpleNamespace(cells=cells)

    monkeypatch.setattr(JUDGE, judge)


def test_view_and_guard():
    grades = {
        "private_0": {"grade": "partial", "confidence": 0.8, "student_message_number": 1},
        "private_1": {"grade": "not_covered"},
    }
    view_args = dict(
        graph=graph(),
        grades=grades,
        asked={"private_0": 1},
        candidate_ids=["private_1"],
        problem=public_problem(),
    )
    view, reverse = writer.build_view(**view_args)
    assert (view, reverse) == writer.build_view(**view_args)
    rows = {reverse[n["id"]]: n for n in view["nodes"]}
    assert rows["private_0"]["category"] == "kind of consideration"
    assert rows["private_1"]["category"] == "condition"
    assert rows["private_0"]["grade"] == "partial"
    assert rows["private_0"]["student_message_number"] == 1
    assert rows["private_2"]["grade"] == "ungraded"
    assert rows["private_0"]["times_asked"] == 1
    assert rows["private_1"]["in_degree"] == rows["private_0"]["out_degree"] == 1
    assert [reverse[n] for n in view["candidate_node_ids"]] == ["private_1"]
    assert "evidence" not in rows["private_0"]
    for text in ["private_0", "Secret proposition number 0", "Secret label 0"]:
        with pytest.raises(ValueError, match="privacy"):
            writer.assert_private_absent({"bad": [text]}, graph())
    view_args["problem"].payload_extra["skeleton"]["categories"]["private_0"] = "Secret label 0"
    with pytest.raises(ValueError, match="privacy"):
        writer.build_view(**view_args)
    view_args["problem"].payload_extra["skeleton"]["categories"]["private_0"] = 2
    with pytest.raises(ValueError, match="text"):
        writer.build_view(**view_args)
    empty = writer.build_view(
        graph=KGGraph(nodes=[], edges=[]),
        grades={},
        asked={},
        candidate_ids=[],
        problem=SimpleNamespace(),
    )
    assert empty[0]["nodes"] == []


def test_guard_checks_nested_content_strings():
    reference = KGGraph(
        nodes=[
            build_node(
                node_type="equation",
                node_id="private_equation",
                attempt_id=42,
                source="reference",
                content={"symbolic": "secret_x = secret_y", "variables": ["secret_x", "secret_y"]},
            )
        ],
        edges=[],
    )
    with pytest.raises(ValueError, match="privacy"):
        writer.assert_private_absent({"nodes": [{"category": "secret_x"}]}, reference)


def test_candidates_discover_first_then_weakest():
    grades = {
        "a": {"grade": "covered"},
        "b": {"grade": "partial"},
        "c": {"grade": "incorrect"},
        "d": {"grade": "not_covered"},
    }
    assert writer.choose_candidates(grades, {}, None) == ("discover", ["d"])
    assert writer.choose_candidates(grades, {"d": 2}, None) == ("probe", ["c"])
    assert writer.choose_candidates(grades, {"d": 2, "c": 2}, None) == ("probe", ["b"])
    assert writer.choose_candidates(grades, {}, ["b"]) == ("probe", ["b"])
    assert writer.choose_candidates(grades, {"b": 2, "c": 2, "d": 2}, None) == ("probe", [])


def test_gpt_grades_use_latest_update():
    data = args()
    assert writer.gpt_grades(data["graph"], data["tally"], data["updates"]) == {
        "private_0": {"grade": "partial"},
        "private_1": {"grade": "not_covered"},
        "private_2": {"grade": "not_covered"},
    }


@pytest.mark.parametrize(("raw", "expected"), [(None, "gpt"), (" JEV ", "jev")])
def test_judge_name(monkeypatch, raw, expected):
    monkeypatch.delenv("APOLLO_SKELETON_WRITER_JUDGE", raising=False)
    if raw is not None:
        monkeypatch.setenv("APOLLO_SKELETON_WRITER_JUDGE", raw)
    assert writer.judge_name() == expected


async def test_jev_grades_keep_the_best_turn(monkeypatch):
    fake_jev(
        monkeypatch,
        [
            {"private_0": "partial", "private_1": "not_covered"},
            {"private_0": "covered", "private_1": "not_covered"},
            {"private_0": "incorrect", "private_1": "not_covered"},
        ],
    )
    transcript = [("student", "one"), ("apollo", "why?"), ("student", "two"), ("student", "three")]
    grades = await writer.jev_grades(graph(), transcript)
    assert grades["private_0"] == {
        "grade": "covered",
        "confidence": 0.9,
        "student_message_number": 2,
    }
    assert grades["private_1"] == {"grade": "not_covered", "confidence": 0.9}


@pytest.mark.parametrize(
    "first",
    [
        "invalid",
        "[]",
        "{}",
        '{"target_node_id": [], "question": "Why?"}',
        '{"target_node_id": "n1", "question": "Why? How?"}',
    ],
)
async def test_retry(first):
    client = Client([first, valid])
    target, question = await writer.write(
        **args(),
        transcript=[("student", "My own thought")],
        fallback_target="private_0",
        client=client,
    )
    assert target == "private_1"
    assert question == "How did you decide that?"
    assert len(client.calls) == 2
    assert len(client.calls[-1]["messages"]) == 3
    payload = json.loads(client.calls[0]["messages"][1]["content"])
    assert payload["mode"] == "discover"
    assert "private_reference_nodes" not in client.calls[0]["messages"][1]["content"]


async def test_fallback_and_model_settings(monkeypatch, caplog):
    monkeypatch.delenv("APOLLO_SKELETON_WRITER_MODEL", raising=False)
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_MODEL", "gpt-5.2")
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_REASONING_EFFORT", "low")
    client = Client([None, "{}"])
    monkeypatch.setattr(unified, "bounded_client", lambda: client)
    with caplog.at_level("INFO"):
        result = await writer.write(**args(), transcript=[], fallback_target="private_0")
    assert result == ("private_0", writer.NEUTRAL_QUESTION)
    assert client.calls[0]["model"] == "gpt-5.2"
    assert client.calls[0]["reasoning_effort"] == "low"
    assert "fallback=True" in caplog.text
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_MODEL", "other-model")
    client = Client([valid])
    await writer.write(**args(), transcript=[], fallback_target="private_0", client=client)
    assert client.calls[0]["model"] == "other-model"
    assert "reasoning_effort" not in client.calls[0]


async def test_write_without_candidates_uses_the_askable_set():
    data = args()
    data["tally"] = [unified.TallyState("private_1", "", "missing", times_asked=2)]
    data["askable_ids"] = ["private_1"]
    client = Client([valid])
    target, _question = await writer.write(
        **data, transcript=[], fallback_target="private_1", client=client
    )
    assert target == "private_1"
    payload = json.loads(client.calls[0]["messages"][1]["content"])
    assert payload["mode"] == "probe"


@pytest.mark.parametrize("flag", ["false", " TRUE "])
async def test_integration(flag, monkeypatch):
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_ENABLED", flag)
    draft = {
        "action": "ask",
        "target_node_id": "private_0",
        "acknowledgement": "Okay.",
        "question": "What is your next step?",
        "tally_updates": [
            {
                "node_id": "private_0",
                "status": "tentative",
                "evidence": {"turn_id": 0, "quote": "New thought"},
            }
        ],
    }
    client = Client([json.dumps(draft), valid])
    data = args()
    result = await unified.evaluate_and_ask(
        reference_graph=data["graph"],
        tally_state=data["tally"],
        problem=data["problem"],
        transcript=[("student", "New thought")],
        budget=unified.QuestionBudget(0, 8),
        client=client,
    )
    assert len(result.tally_updates) == 1
    if flag == "false":
        assert len(client.calls) == 1
        assert result.reply == "Okay. What is your next step?"
    else:
        assert len(client.calls) == 2
        assert result.reply == "How did you decide that?"
        assert result.target_node_id == "private_2"
        assert not result.fallback_served  # controller charges this target
        payload = json.loads(client.calls[1]["messages"][1]["content"])
        assert any(n["grade"] == "partial" for n in payload["skeleton"]["nodes"])


async def test_done_and_budget_skip_writer(monkeypatch):
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_ENABLED", "on")
    data = args()
    for budget in [unified.QuestionBudget(0, 8), unified.QuestionBudget(8, 8)]:
        client = Client(['{"action": "done"}'])
        result = await unified.evaluate_and_ask(
            reference_graph=data["graph"],
            tally_state=data["tally"],
            problem=data["problem"],
            transcript=[],
            budget=budget,
            client=client,
        )
        assert result.action == "done"
        assert len(client.calls) == (budget.questions_asked == 0)


def test_metadata_survives_production_schema():
    base = dict(
        id="p",
        concept_id="c",
        difficulty="standard",
        problem_text="Public",
        reference_solution=[
            dict(
                step=1,
                entry_type="condition",
                id="private_0",
                content={"applies_when": "Secret proposition"},
            )
        ],
    )
    metadata = {"categories": {"private_0": "kind of consideration"}}
    for extra in [{"skeleton": metadata}, {"payload_extra": {"skeleton": metadata}}, {}]:
        problem = Problem.model_validate({**base, **extra})
        assert problem.skeleton == (metadata if extra else {})
        assert "skeleton" not in problem.model_dump()


def schema_problem():
    return Problem.model_validate(
        dict(
            id="p",
            concept_id="c",
            difficulty="intro",
            problem_text="Public problem?",
            reference_solution=[
                dict(
                    step=i + 1,
                    entry_type="condition",
                    id=f"private_{i}",
                    content={"applies_when": f"Secret statement {i}"},
                )
                for i in range(3)
            ],
        )
    )


async def plan(db, transcript=(("student", "My idea"),)):
    from apollo.smart_questions import controller

    return await controller.plan_next_question(
        db,
        course_id=1,
        session_id=2,
        attempt_id=42,
        problem=schema_problem(),
        transcript=list(transcript),
        turn_index=0,
    )


@pytest.mark.parametrize("fallback", [False, True])
async def test_controller_records_writer_target(monkeypatch, fallback):
    from apollo.smart_questions.tests.test_controller import _DB

    monkeypatch.setenv("APOLLO_SKELETON_WRITER_ENABLED", "true")
    monkeypatch.delenv("APOLLO_SKELETON_WRITER_JUDGE", raising=False)
    monkeypatch.setenv("APOLLO_WRONGNESS_LEVEL", "0")
    draft = json.dumps(
        dict(
            action="ask",
            target_node_id="private_0",
            acknowledgement="Private acknowledgement",
            question="Private question?",
            tally_updates=[],
        )
    )
    client = Client([draft, "{}", "{}"] if fallback else [draft, valid])
    monkeypatch.setattr(unified, "bounded_client", lambda: client)
    db = _DB([], 1)
    result = await plan(db)
    expected = "private_0" if fallback else "private_2"
    assert result.target_node_id == expected
    assert len(db.added) == 1
    row = db.added[0]
    assert row.reference_node_id == expected
    assert row.times_asked == 1
    assert row.last_asked_turn == 1
    assert row.question == (writer.NEUTRAL_QUESTION if fallback else "How did you decide that?")


def jev_env(monkeypatch, client):
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_ENABLED", "true")
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_JUDGE", "jev")
    monkeypatch.setenv("APOLLO_WRONGNESS_LEVEL", "0")
    monkeypatch.setattr(unified, "bounded_client", lambda: client)


async def test_jev_is_the_only_grader(monkeypatch):
    from apollo.smart_questions.tests.test_controller import _DB

    client = Client([valid])
    jev_env(monkeypatch, client)
    fake_jev(
        monkeypatch,
        [{"private_0": "covered", "private_1": "incorrect", "private_2": "not_covered"}],
    )
    db = _DB([], 1)
    result = await plan(db)
    assert result.action == "ask"
    assert result.target_node_id == "private_2"  # untouched item before the weak one
    assert len(client.calls) == 1  # the writer only: no unified grading call
    payload = json.loads(client.calls[0]["messages"][1]["content"])
    assert payload["mode"] == "discover"
    states = {row.reference_node_id: row for row in db.added}
    assert states["private_0"].state == "understood"
    assert states["private_0"].evidence == [{"turn_id": 0, "quote": "My idea"}]
    assert states["private_1"].state == "conflicting"
    assert states["private_2"].state == "missing"
    assert states["private_2"].evidence == []
    assert states["private_2"].last_asked_turn == 1
    assert [topic.node_id for topic in result.covered_topics] == ["private_0"]


@pytest.mark.parametrize("cap", ["8", "0"])
async def test_jev_stops_when_covered_or_out_of_budget(monkeypatch, cap):
    from apollo.smart_questions.tests.test_controller import _DB

    client = Client([])
    jev_env(monkeypatch, client)
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_CAP", cap)
    label = "covered" if cap == "8" else "not_covered"
    fake_jev(monkeypatch, [{f"private_{i}": label for i in range(3)}])
    result = await plan(_DB([]))
    assert result.action == "done"
    assert client.calls == []


async def test_jev_neutral_fallback_is_not_charged_as_a_probe(monkeypatch):
    from apollo.smart_questions.tests.test_controller import _DB

    client = Client(["{}", "{}"])
    jev_env(monkeypatch, client)
    fake_jev(monkeypatch, [{f"private_{i}": "not_covered" for i in range(3)}])
    db = _DB([])
    result = await plan(db)
    assert result.question == writer.NEUTRAL_QUESTION
    assert result.target_node_id == "private_0"
    assert {row.reference_node_id: row.times_asked for row in db.added}["private_0"] == 0


async def test_jev_failure_falls_back_to_the_unified_call(monkeypatch, caplog):
    from apollo.smart_questions.tests.test_controller import _DB

    async def broken(*_args, **_kwargs):
        raise RuntimeError("jev down")

    draft = json.dumps(
        dict(
            action="ask",
            target_node_id="private_0",
            acknowledgement="Okay.",
            question="Private question?",
            tally_updates=[],
        )
    )
    client = Client([draft, valid])
    jev_env(monkeypatch, client)
    monkeypatch.setattr(JUDGE, broken)
    with caplog.at_level("WARNING"):
        result = await plan(_DB([], 1))
    assert "jev_failed error=RuntimeError" in caplog.text
    assert len(client.calls) == 2  # unified grading call, then the writer
    assert result.question == "How did you decide that?"


async def test_enabled_done_challenge_preserves_existing_turn(monkeypatch):
    monkeypatch.setenv("APOLLO_SKELETON_WRITER_ENABLED", "true")
    monkeypatch.setattr(
        unified.challenge,
        "resolve",
        lambda **kwargs: SimpleNamespace(reply="What did you mean earlier?", node_id="private_0"),
    )
    data = args()
    client = Client(['{"action": "done"}'])
    result = await unified.evaluate_and_ask(
        reference_graph=data["graph"],
        tally_state=data["tally"],
        problem=data["problem"],
        transcript=[],
        budget=unified.QuestionBudget(0, 8),
        client=client,
        challenge_gate=True,
    )
    assert result.reply == "What did you mean earlier?"
    assert len(client.calls) == 1
