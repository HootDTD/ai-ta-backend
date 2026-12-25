import json
from types import SimpleNamespace

import pytest

from apollo.ontology import KGGraph, build_node
from apollo.smart_questions import prompts, unified


@pytest.fixture(autouse=True)
def _run_mocked_calls_inline(monkeypatch):
    async def inline(function, /, *args, **kwargs):
        return function(*args, **kwargs)

    monkeypatch.setattr(unified.asyncio, "to_thread", inline)


def _graph() -> KGGraph:
    return KGGraph(
        nodes=[
            build_node(
                node_type="definition",
                node_id="a",
                attempt_id=1,
                source="reference",
                content={"concept": "pressure", "meaning": "force divided by area"},
            ),
            build_node(
                node_type="procedure_step",
                node_id="b",
                attempt_id=1,
                source="reference",
                content={"action": "multiply by area", "purpose": "find force"},
            ),
        ],
        edges=[],
    )


def _state(*, asked=0, status="missing", graded_asked=0, graded_status="missing"):
    return (
        unified.TallyState("a", "pressure", status, times_asked=asked),
        unified.TallyState("b", "multiply by area", graded_status, times_asked=graded_asked),
    )


def _draft(
    *,
    action="ask",
    target="a",
    acknowledgement="That helps.",
    question="Why does pressure work?",
    updates=None,
):
    return {
        "tally_updates": updates
        if updates is not None
        else [
            {
                "node_id": "a",
                "status": "tentative",
                "evidence": {"turn_id": 0, "quote": "I use pressure"},
            }
        ],
        "action": action,
        "target_node_id": target,
        "acknowledgement": acknowledgement,
        "question": question,
    }


def _kwargs(**overrides):
    values = {
        "transcript": [("student", "I use pressure here")],
        "reference_graph": _graph(),
        "problem": SimpleNamespace(problem_text="Why does pressure work?"),
        "tally_state": _state(),
        "budget": unified.QuestionBudget(questions_asked=0, cap=8),
    }
    values.update(overrides)
    return values


@pytest.mark.asyncio
async def test_one_call_round_trips_tally_payload_budget_and_update(monkeypatch):
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(_draft())

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    result = await unified.evaluate_and_ask(**_kwargs())

    assert len(calls) == 1
    payload = calls[0]["payload"]
    assert list(payload) == [
        "public_problem",
        "public_question_parts",
        "private_reference_nodes",
        "private_reference_edges",
        "tally_state",
        "budget",
        "transcript",
    ]
    assert payload["tally_state"][0] == {
        "node_id": "a",
        "label": "pressure",
        "status": "missing",
        "evidence": [],
        "times_asked": 0,
        "last_asked_turn": None,
    }
    assert payload["budget"] == {
        "questions_asked": 0,
        "cap": 8,
        "reserved_for_graded": 1,
        "askable_node_ids": ["b", "a"],
    }
    assert payload["transcript"][0]["turn_id"] == 0
    assert result.tally_updates == (
        unified.TallyUpdate("a", "tentative", unified.EvidenceQuote(0, "I use pressure")),
    )
    assert result.reply == "That helps. Why does pressure work?"


@pytest.mark.asyncio
async def test_payload_lists_graded_nodes_first_and_flags_them(monkeypatch):
    """P1.2a: the grader only scores graded node types, so the model sees them
    first and is told which nodes it may target."""
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(_draft(target="b"))

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    await unified.evaluate_and_ask(**_kwargs())

    nodes = calls[0]["payload"]["private_reference_nodes"]
    assert [node["node_id"] for node in nodes] == ["b", "a"]
    assert [node["graded"] for node in nodes] == [True, False]


@pytest.mark.asyncio
async def test_done_is_honored_with_missing_nodes(monkeypatch, caplog):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(action="done", target=None, question=None)),
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs())
    assert result.action == "done"
    assert result.target_node_id is None
    assert "action=done" in caplog.text


@pytest.mark.asyncio
async def test_budget_exhausted_skips_llm_and_below_cap_calls(monkeypatch, caplog):
    calls = 0

    def fake_call(**kwargs):
        nonlocal calls
        calls += 1
        return json.dumps(_draft(target="b"))

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    with caplog.at_level("INFO"):
        exhausted = await unified.evaluate_and_ask(**_kwargs(budget=unified.QuestionBudget(8, 8)))
    assert exhausted.action == "done"
    assert calls == 0
    assert "fallback_reason=budget_exhausted" in caplog.text
    assert (
        await unified.evaluate_and_ask(**_kwargs(budget=unified.QuestionBudget(7, 8)))
    ).action == "ask"
    assert calls == 1


@pytest.mark.asyncio
async def test_invalid_target_defaults_to_the_first_askable_graded_node(monkeypatch):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(target="unknown", question="What happens next?")),
    )
    result = await unified.evaluate_and_ask(**_kwargs())
    assert result.target_node_id == "b"
    assert result.question == "What happens next?"


@pytest.mark.asyncio
async def test_last_questions_are_reserved_for_open_graded_nodes(monkeypatch, caplog):
    """P1.2a: with one question left and one graded node still open, an ungraded
    target is regenerated against the askable list instead of being served."""
    drafts = [
        _draft(target="a", question="What is pressure?"),
        _draft(target="b", question="What do you do with the area?"),
    ]
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(drafts[len(calls) - 1])

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs(budget=unified.QuestionBudget(7, 8)))

    assert len(calls) == 2
    assert calls[1]["messages"][:2] == calls[0]["messages"]
    assert calls[1]["messages"][3]["content"] == prompts.off_policy_feedback(("b",))
    assert "b" in calls[1]["messages"][3]["content"]
    assert result.target_node_id == "b"
    assert result.question == "What do you do with the area?"
    assert "fallback_reason=off_policy_regenerated" in caplog.text
    assert "graded_only=True" in caplog.text


@pytest.mark.asyncio
async def test_second_off_policy_draft_falls_back_to_the_public_clause(monkeypatch, caplog):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(target="a", question="What is pressure?")),
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs(budget=unified.QuestionBudget(7, 8)))

    assert result.target_node_id == "b"
    assert result.reply == "Why does pressure work?"
    assert "fallback_reason=off_policy_exhausted" in caplog.text
    # The blunt clause is not a probe of node b — the caller must not charge one.
    assert result.fallback_served is True


@pytest.mark.asyncio
async def test_a_draft_that_is_both_off_policy_and_malformed_gets_both_corrections(
    monkeypatch, caplog
):
    """A single regenerate has to carry BOTH complaints: correcting only the
    target left the malformed shape unfixed, so a repairable reply was thrown
    away and the student got a raw restatement of the problem prompt."""
    drafts = [
        _draft(target="a", acknowledgement="Nice.", question="What is x? And why?"),
        _draft(target="b", acknowledgement=None, question="What do you do with the area?"),
    ]
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(drafts[len(calls) - 1])

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs(budget=unified.QuestionBudget(7, 8)))

    feedback = calls[1]["messages"][3]["content"]
    assert prompts.off_policy_feedback(("b",)) in feedback
    assert prompts.MALFORMED_FEEDBACK in feedback
    assert result.target_node_id == "b"
    assert result.reply == "What do you do with the area?"
    assert result.fallback_served is False
    assert "fallback_reason=off_policy_regenerated" in caplog.text


@pytest.mark.asyncio
async def test_a_node_probed_twice_is_no_longer_targetable(monkeypatch):
    """P2.4: the two-asks-per-node cap is enforced in code, not in the prompt."""
    drafts = [
        _draft(target="b", question="Say more about the area?"),
        _draft(target="a", question="What is pressure?"),
    ]
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(drafts[len(calls) - 1])

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    result = await unified.evaluate_and_ask(**_kwargs(tally_state=_state(graded_asked=2)))

    assert calls[0]["payload"]["budget"]["askable_node_ids"] == ["a"]
    assert len(calls) == 2
    assert result.target_node_id == "a"


@pytest.mark.asyncio
async def test_no_probeable_node_forces_done_while_keeping_this_turn_updates(monkeypatch, caplog):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(target="a")),
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(
            **_kwargs(tally_state=_state(status="understood", asked=2, graded_asked=2))
        )

    assert result.action == "done"
    assert result.target_node_id is None
    assert result.reply is None
    assert result.tally_updates == (
        unified.TallyUpdate("a", "tentative", unified.EvidenceQuote(0, "I use pressure")),
    )
    assert "fallback_reason=no_probeable_node" in caplog.text


@pytest.mark.asyncio
async def test_done_is_not_forced_while_any_node_is_still_probeable(monkeypatch):
    """The code-enforced `done` (P2.4) fires ONLY on an empty askable set — one
    capped node must never end the conversation while another node is open."""
    monkeypatch.setattr(unified, "_call_unified", lambda **kwargs: json.dumps(_draft(target="a")))
    result = await unified.evaluate_and_ask(
        **_kwargs(tally_state=_state(graded_status="tentative", graded_asked=2))
    )
    assert result.action == "ask"
    assert result.target_node_id == "a"


@pytest.mark.asyncio
async def test_belt_hit_is_served_as_is_and_logged(monkeypatch, caplog):
    calls = 0

    def fake_call(**kwargs):
        nonlocal calls
        calls += 1
        return json.dumps(_draft(acknowledgement=None, question="What did Toffler say?"))

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    graph = KGGraph(
        nodes=[
            build_node(
                node_type="definition",
                node_id="a",
                attempt_id=1,
                source="reference",
                content={"concept": "Toffler", "meaning": "private theory"},
            )
        ],
        edges=[],
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(
            **_kwargs(
                reference_graph=graph,
                tally_state=(unified.TallyState("a", "Toffler", "missing"),),
            )
        )
    assert calls == 1
    assert result.reply == "What did Toffler say?"
    assert "fallback_reason=None" in caplog.text
    assert "belt_hit_served=True" in caplog.text


@pytest.mark.asyncio
async def test_malformed_gets_one_regenerate_with_append_only_prefix(monkeypatch, caplog):
    drafts = [
        _draft(question="This is not a question"),
        _draft(acknowledgement=None, question="What happens next?"),
    ]
    calls = []

    def fake_call(**kwargs):
        calls.append(kwargs)
        return json.dumps(drafts[len(calls) - 1])

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs())
    assert len(calls) == 2
    assert calls[1]["messages"][:2] == calls[0]["messages"]
    assert calls[1]["messages"][2] == {"role": "assistant", "content": json.dumps(drafts[0])}
    assert calls[1]["messages"][3]["content"] == prompts.MALFORMED_FEEDBACK
    assert result.reply == "What happens next?"
    assert "fallback_reason=malformed_regenerated" in caplog.text
    assert "belt_hit_served=False" in caplog.text


@pytest.mark.asyncio
async def test_malformed_regenerate_with_belt_hit_is_served(monkeypatch, caplog):
    drafts = [
        _draft(question="This is not a question"),
        _draft(acknowledgement=None, question="What did Toffler say?"),
    ]
    calls = 0

    def fake_call(**kwargs):
        nonlocal calls
        result = drafts[calls]
        calls += 1
        return json.dumps(result)

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    graph = KGGraph(
        nodes=[
            build_node(
                node_type="definition",
                node_id="a",
                attempt_id=1,
                source="reference",
                content={"concept": "Toffler", "meaning": "private theory"},
            )
        ],
        edges=[],
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(
            **_kwargs(
                reference_graph=graph,
                tally_state=(unified.TallyState("a", "Toffler", "missing"),),
            )
        )
    assert calls == 2
    assert result.reply == "What did Toffler say?"
    assert "fallback_reason=malformed_regenerated" in caplog.text
    assert "belt_hit_served=True" in caplog.text


@pytest.mark.asyncio
async def test_double_malformed_serves_verbatim_public_clause(monkeypatch, caplog):
    calls = 0

    def fake_call(**kwargs):
        nonlocal calls
        calls += 1
        return json.dumps(_draft(question="This is not a question"))

    monkeypatch.setattr(unified, "_call_unified", fake_call)
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(**_kwargs())
    assert calls == 2
    assert result.reply == "Why does pressure work?"
    assert "fallback_reason=malformed_exhausted" in caplog.text
    assert "belt_hit_served=False" in caplog.text
    assert result.fallback_served is True


@pytest.mark.asyncio
async def test_a_real_served_question_is_not_flagged_as_a_fallback(monkeypatch):
    monkeypatch.setattr(unified, "_call_unified", lambda **kwargs: json.dumps(_draft(target="b")))
    assert (await unified.evaluate_and_ask(**_kwargs())).fallback_served is False


@pytest.mark.asyncio
async def test_repeated_question_is_served_and_logged(monkeypatch, caplog):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(acknowledgement=None)),
    )
    with caplog.at_level("INFO"):
        result = await unified.evaluate_and_ask(
            **_kwargs(transcript=[("apollo", "Why does pressure work?")])
        )
    assert result.question == "Why does pressure work?"
    assert "repeated_question_served=True" in caplog.text


def test_prompt_hygiene_schema_and_model_call(monkeypatch):
    captured = {}

    class Completions:
        def create(self, **kwargs):
            captured.update(kwargs)
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    monkeypatch.delenv("APOLLO_UNIFIED_QUESTION_MODEL", raising=False)
    monkeypatch.delenv("APOLLO_UNIFIED_QUESTION_REASONING_EFFORT", raising=False)
    monkeypatch.setattr(
        unified,
        "bounded_client",
        lambda: SimpleNamespace(chat=SimpleNamespace(completions=Completions())),
    )
    unified._call_unified(payload={})
    prompt = captured["messages"][0]["content"]
    assert captured["model"] == "gpt-5.2"
    assert captured["reasoning_effort"] == "medium"
    assert "tally_updates" in captured["response_format"]["json_schema"]["schema"]["required"]
    assert "future shock" not in prompt.casefold()
    assert "every student-facing subject-matter word" not in prompt
    assert "Recompute the entire tally" not in prompt
    assert "Never introduce an example, relationship" not in prompt


def test_prompt_encodes_graded_priority_and_the_code_enforced_askable_set():
    prompt = prompts.SYSTEM_PROMPT
    # Re-probing must lean on the durable counter and vary the wording.
    assert "times_asked" in prompt
    assert "different angle" in prompt
    # The cap and the graded reservation are enforced in code; the prompt states the contract.
    assert "askable_node_ids" in prompt
    assert "graded" in prompt
    # The dead decline flag is gone from the contract (P2.4).
    assert "student_declined" not in prompt


def test_schema_drops_the_dead_decline_flag():
    update_schema = unified._schema()["schema"]["properties"]["tally_updates"]["items"]
    assert update_schema["required"] == ["node_id", "status", "evidence"]
    assert "student_declined" not in update_schema["properties"]


def test_rejected_evidence_is_logged_by_the_single_validator(caplog):
    decoded = _draft(
        updates=[
            {
                "node_id": "a",
                "status": "understood",
                "evidence": {"turn_id": 0, "quote": "never said this"},
            }
        ]
    )
    with caplog.at_level("WARNING"):
        assert (
            unified._decode_updates(
                decoded, valid_ids={"a"}, transcript=[("student", "something else")]
            )
            == ()
        )
    assert "apollo_question_evidence_rejected" in caplog.text


def test_normalized_matcher_accepts_drift_but_persists_the_students_own_words():
    """Q1: the quote only has to match the student's words, not their typography —
    but what is STORED is the student's raw text, because `done.py` hands these
    quotes to the transcript adjudicator as "the student said" (P1.3)."""
    decoded = _draft(
        updates=[
            {
                "node_id": "a",
                "status": "understood",
                "evidence": {"turn_id": 0, "quote": "Pressure IS, force over area"},
            }
        ]
    )
    assert unified._decode_updates(
        decoded,
        valid_ids={"a"},
        transcript=[("student", "well, pressure is force over area!")],
    ) == (
        unified.TallyUpdate(
            "a", "understood", unified.EvidenceQuote(0, "pressure is force over area")
        ),
    )


def test_verbatim_span_returns_the_raw_slice_or_none():
    assert unified._verbatim_span("HELLO there", "Well, hello there!") == "hello there"
    # Punctuation INSIDE the student's span is preserved, not normalized away.
    assert unified._verbatim_span("x matters really", "well x matters, really!") == (
        "x matters, really"
    )
    assert unified._verbatim_span("never said", "something else") is None
    assert unified._verbatim_span("...", "anything") is None
    assert unified._verbatim_span(None, "anything") is None
    assert unified._verbatim_span("quote", "") is None


def test_question_cap_default_override_and_malformed(monkeypatch):
    monkeypatch.delenv("APOLLO_UNIFIED_QUESTION_CAP", raising=False)
    assert unified.question_cap() == 8
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_CAP", "3")
    assert unified.question_cap() == 3
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_CAP", "bad")
    assert unified.question_cap() == 8


@pytest.mark.asyncio
async def test_debug_log_flag_reports_belt_verdicts(monkeypatch, caplog):
    monkeypatch.setattr(
        unified,
        "_call_unified",
        lambda **kwargs: json.dumps(_draft(acknowledgement=None, question="What did Toffler say?")),
    )
    monkeypatch.setenv("APOLLO_UNIFIED_QUESTION_DEBUG_LOG", "true")
    graph = KGGraph(
        nodes=[
            build_node(
                node_type="definition",
                node_id="a",
                attempt_id=1,
                source="reference",
                content={"concept": "Toffler", "meaning": "private theory"},
            )
        ],
        edges=[],
    )
    with caplog.at_level("INFO"):
        await unified.evaluate_and_ask(
            **_kwargs(
                reference_graph=graph,
                tally_state=(unified.TallyState("a", "Toffler", "missing"),),
            )
        )
    assert "apollo_unified_question_debug" in caplog.text
    assert "belt_hit=True" in caplog.text
    assert "toffler" in caplog.text
    assert "final='What did Toffler say?'" in caplog.text


def test_private_helpers_and_invalid_updates():
    assert unified._public_question_parts("First? And second? ") == ["First", "And second"]
    decoded = _draft(
        updates=[
            {
                "node_id": "a",
                "status": "understood",
                "evidence": {"turn_id": 0, "quote": "never said"},
            },
            {"node_id": "unknown", "status": "missing", "evidence": None},
            None,
        ]
    )
    assert (
        unified._decode_updates(decoded, valid_ids={"a"}, transcript=[("student", "hello")]) == ()
    )
    # A `missing` update needs no evidence; a non-`missing` one with an unusable
    # turn_id is dropped by the single validator.
    unusable = _draft(
        updates=[
            {"node_id": "a", "status": "missing", "evidence": None},
            {"node_id": "b", "status": "understood", "evidence": {"turn_id": "0", "quote": "hi"}},
        ]
    )
    assert unified._decode_updates(
        unusable, valid_ids={"a", "b"}, transcript=[("student", "hi")]
    ) == (unified.TallyUpdate("a", "missing", None),)
    assert unified._decode("not json") == {}
    assert unified._decode_updates({"tally_updates": None}, valid_ids={"a"}, transcript=[]) == ()
    assert (
        unified._fallback_public_question(
            public_parts=[], reference_graph=_graph(), target_node_id="a"
        )
        == "?"
    )
    assert (
        unified._fallback_public_question(
            public_parts=["Only one"], reference_graph=_graph(), target_node_id="missing-node"
        )
        == "Only one?"
    )


@pytest.mark.parametrize(
    ("evidence", "reason", "turn", "length"),
    [
        ({"turn_id": 0, "quote": "zebra ... pressure"}, "quote_not_verbatim", "0", 18),
        ({"turn_id": "0", "quote": "zebra marker"}, "bad_turn_id", "None", 12),
        (None, "no_evidence", "None", 0),
    ],
    ids=["reworded", "bad_turn_id", "no_evidence"],
)
def test_a_rejected_quote_is_logged_by_reason_and_length(caplog, evidence, reason, turn, length):
    caplog.set_level("DEBUG")

    updates = unified._decode_updates(
        {"tally_updates": [{"node_id": "a", "status": "tentative", "evidence": evidence}]},
        valid_ids={"a"},
        transcript=[("student", "zebra marker I use pressure")],
    )

    assert updates == ()
    assert "zebra" not in caplog.text
    assert (
        f"apollo_question_evidence_rejected node_id=a status=tentative reason={reason} "
        f"turn_id={turn} quote_len={length}" in caplog.text
    )
