"""The hand-authored intermediate_micro pack must meet the same bar as an upload.

Every committed problem is validated exactly as it sits on disk:

  - it loads through the production ``Problem`` schema and builds a typed KG;
  - ``validate_reference_graph`` accepts it (every node keyed and on a path);
  - it passes the nine-gate promotion lint with EVERY gate active, and gate 9
    (the solve-and-check oracle) returns ``verified`` — the governing equations
    are solved independently and compared with the stated answer.

The pack-level tests pin the vocabulary rules the live parser and the lint rely
on (SymPy-safe symbol names, alias targets, misconception anchors).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from apollo.agent.output_filter import _tokenize
from apollo.persistence.learner_model_seed import validate_reference_graph
from apollo.provisioning.problem_hash import problem_dup_hash
from apollo.provisioning.promotion_lint import (
    ALL_PROMOTION_GATES,
    PromotionVerified,
    content_active_gates,
    run_promotion_lint,
)
from apollo.resolution.tiers import _fuzzy_ratio
from apollo.schemas.problem import Problem
from apollo.subjects import ForbiddenNamedLaws

_ROOT = Path(__file__).resolve().parents[2] / "subjects" / "intermediate_micro" / "concepts"

_CONCEPTS = [
    "budget_line",
    "cobb_douglas_demand",
    "corner_and_kink_demand",
    "hicks_decomposition",
    "lagrange_utility_maximization",
    "marginal_rate_of_substitution",
    "quasilinear_demand",
    "tangency_condition",
]

_PACK_FILES = [
    "canonical_symbols.json",
    "normalization_map.json",
    "solver_hints.json",
    "forbidden_named_laws.json",
    "concept_dag.json",
    "misconceptions.json",
    "parser_prompt_template.md",
]

# Names ``sympy.parse_expr`` resolves to a built-in object instead of a plain
# symbol (or, for ``lambda``, a Python keyword it cannot parse at all).
_SYMPY_UNSAFE = {"lambda", "I", "E", "N", "S", "Q", "O", "beta", "gamma", "zeta", "pi"}

_PROBLEM_PATHS = sorted(_ROOT.glob("*/problems/problem_*.json"))

# Correct things a student may say that sit close to a misconception: negations,
# contrasts and the right way round of a ratio. No trigger phrase may fire on them.
_CORRECT_CONTRASTS = {
    "marginal_rate_of_substitution": [
        "the MRS is a ratio of marginal utilities, not the level of utility",
        "do not plug the bundle into the utility function to get the MRS",
        "the MRS is MU1 over MU2, the marginal utility of good 1 over that of good 2",
        "the MRS changes as she moves along the indifference curve",
    ],
    "budget_line": [
        "income changes the intercepts but not the slope",
        "an intercept equals income divided by a price",
        "the slope is minus the price ratio, not the reciprocal of the price ratio",
        "the slope is minus the price of good 1 over the price of good 2",
    ],
    "tangency_condition": [
        "the MRS is higher than the price ratio so she should buy more of good 1 and less of good 2",
        "set the MRS equal to the price ratio and then use the budget line",
    ],
    "lagrange_utility_maximization": [
        "lambda is the marginal utility of income, not the price of good 1",
        "we need all three first-order conditions, including the budget constraint",
    ],
    "cobb_douglas_demand": [
        "a higher price of good 2 does not change how much good 1 she buys",
        "when p2 rises she buys less of good 2 but the same amount of good 1",
        "the share of income spent on good 1 is a over a plus b",
    ],
    "corner_and_kink_demand": [
        "we cannot take the derivative of the min function",
        "she does not spend half the income on each good",
        "we should not split the budget evenly",
        "we cannot use the tangency condition at the kink",
    ],
    "quasilinear_demand": [
        "more income means more of good 2, not more good 1",
        "the tangency solution always works only if she can afford it",
        "the MRS does not depend on x2",
    ],
    "hicks_decomposition": [
        "the income effect is the parallel shift, and the substitution effect comes from "
        "the change in the price ratio",
        "tangency at the new price ratio, not the original price ratio",
        "use the new prices for bundle B, not the old prices",
        "we do not find bundle B with her actual income",
        "the substitution effect is the move from A to B and the income effect is from B to C",
    ],
}


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def test_pack_has_the_eight_concepts() -> None:
    assert sorted(p.name for p in _ROOT.iterdir() if p.is_dir()) == _CONCEPTS


def test_pack_has_twenty_four_problems_with_unique_ids() -> None:
    ids = [_load(p)["id"] for p in _PROBLEM_PATHS]
    assert len(ids) == 24
    assert len(set(ids)) == 24


def test_no_two_problems_are_duplicates_of_each_other() -> None:
    """Gate 8 compares a problem with the ones already stored, and the per-problem
    lint below runs it against an empty set, so duplicates inside the pack are
    checked here with the same content hash."""
    hashes = {problem_dup_hash(Problem.model_validate(_load(p))) for p in _PROBLEM_PATHS}
    assert len(hashes) == 24


@pytest.mark.parametrize("concept", _CONCEPTS)
def test_concept_vocabulary_is_complete_and_parseable(concept: str) -> None:
    cdir = _ROOT / concept
    for name in _PACK_FILES:
        assert (cdir / name).is_file(), f"{concept}: missing {name}"

    symbols = _load(cdir / "canonical_symbols.json")
    names = symbols["symbols"]
    assert names and len(names) == len(set(names))
    assert not (set(names) & _SYMPY_UNSAFE), f"{concept}: SymPy-unsafe symbol"
    assert set(symbols["description"]) == set(names)

    norm = _load(cdir / "normalization_map.json")
    assert set(norm.values()) <= set(names), f"{concept}: alias maps to an unknown symbol"

    template = (cdir / "parser_prompt_template.md").read_text(encoding="utf-8")
    assert "{{concept_name}}" in template

    difficulties = sorted(
        _load(p)["difficulty"] for p in (cdir / "problems").glob("problem_*.json")
    )
    assert difficulties == ["hard", "intro", "standard"]


@pytest.mark.parametrize("concept", _CONCEPTS)
def test_misconceptions_oppose_real_reference_nodes(concept: str) -> None:
    cdir = _ROOT / concept
    entity_keys = {
        step["entity_key"]
        for path in (cdir / "problems").glob("problem_*.json")
        for step in _load(path)["reference_solution"]
    }
    misconceptions = _load(cdir / "misconceptions.json")["misconceptions"]
    assert len(misconceptions) == 3
    for entry in misconceptions:
        assert entry["key"].startswith("misc.")
        assert entry["opposes"] in entity_keys, f"{concept}: {entry['key']} opposes a missing node"
        # May be empty: a misconception that only reorders correct words (swapping
        # the two effects) cannot be told apart by word-order-blind matching.
        assert isinstance(entry["trigger_phrases"], list)


def _concept_problems(concept: str) -> list[dict]:
    return [_load(p) for p in sorted((_ROOT / concept / "problems").glob("problem_*.json"))]


@pytest.mark.parametrize("concept", _CONCEPTS)
def test_no_forbidden_word_is_in_the_concept_s_own_problem_texts(concept: str) -> None:
    """The output pre-filter rejects a reply outright (no fallback) when it uses
    a forbidden word the student has not said yet. Nothing calls that filter
    today, but if it is wired back in, a forbidden word that the problem
    statement itself uses would make Apollo fail for echoing the question."""
    forbidden = set(
        ForbiddenNamedLaws(**_load(_ROOT / concept / "forbidden_named_laws.json")).all_terms()
    )
    for problem in _concept_problems(concept):
        used = set(_tokenize(problem["problem_text"])) & forbidden
        assert not used, f"{problem['id']}: problem text uses forbidden {sorted(used)}"


@pytest.mark.parametrize("concept", _CONCEPTS)
def test_no_misconception_phrase_fires_on_the_reference_solution(concept: str) -> None:
    """Trigger phrases are matched with an order-insensitive token-set ratio at
    0.9, so a phrase made only of words a correct explanation also uses (an
    inverted ratio, say) would tag correct teaching as a misconception. Every
    phrase must stay below the threshold against the problem statements, the
    reference solutions' own wording, and a list of correct contrasting
    statements (in the case they are written in and in lower case, since the
    match is case-sensitive)."""
    correct_wording = [
        variant for line in _CORRECT_CONTRASTS[concept] for variant in (line, line.lower())
    ]
    for problem in _concept_problems(concept):
        correct_wording.append(problem["problem_text"])
        for step in problem["reference_solution"]:
            correct_wording += [v for v in step["content"].values() if isinstance(v, str)]
    for entry in _load(_ROOT / concept / "misconceptions.json")["misconceptions"]:
        for phrase in entry["trigger_phrases"]:
            score, text = max((_fuzzy_ratio(text, phrase), text) for text in correct_wording)
            assert score < 0.9, f"{entry['key']}: {phrase!r} matches correct wording {text!r}"


def test_review_digest_is_in_step_with_the_problem_files() -> None:
    """REVIEW.md is a generated reading copy; the JSON is authoritative. It must
    carry every problem's statement and final answer as they stand on disk."""
    digest = (_ROOT.parent / "REVIEW.md").read_text(encoding="utf-8")
    for path in _PROBLEM_PATHS:
        problem = _load(path)
        final = [
            step["content"]["symbolic"]
            for step in problem["reference_solution"]
            if step["entry_type"] == "equation" and step["id"].endswith("_answer")
        ]
        assert len(final) == 1, f"{problem['id']}: expected one final-answer equation"
        assert f"> {problem['problem_text']}\n" in digest, f"{problem['id']}: statement differs"
        assert f"`{problem['id']}`" in digest
        assert f"**Answer:** `{final[0]}`" in digest, f"{problem['id']}: answer differs"


@pytest.mark.parametrize(
    "path",
    _PROBLEM_PATHS,
    ids=lambda p: p.parent.parent.name + "/" + p.name,
)
def test_problem_passes_every_promotion_gate(path: Path) -> None:
    concept_dir = path.parent.parent
    symbols = _load(concept_dir / "canonical_symbols.json")["symbols"]
    norm = _load(concept_dir / "normalization_map.json")
    graph = _load(path)

    assert graph["concept_id"] == concept_dir.name
    problem = Problem.model_validate(graph)
    kg = problem.to_kg_graph(attempt_id=0)
    assert len(kg.by_type("procedure_step")) >= 2
    # only these four node types are graded; a problem must carry real substance
    graded = [
        s
        for s in problem.reference_solution
        if s.entry_type in ("equation", "condition", "simplification", "procedure_step")
    ]
    assert len(graded) >= 5

    validation = validate_reference_graph(graph)
    assert validation.ok, validation.errors

    # numeric givens and target must be symbols the concept owns
    assert set(graph["given_values"]) <= set(symbols)
    assert graph["target_unknown"] in symbols

    active = content_active_gates(graph)
    assert active == ALL_PROMOTION_GATES, f"{path.name}: gates {sorted(active)} active"
    result = run_promotion_lint(
        graph,
        canonical_symbols=set(symbols),
        normalization_map=norm,
        existing_problem_hashes=set(),
        active_gates=active,
    )
    assert result.ok, f"{path.name}: gate {result.failed_gate}: {result.diagnostic}"
    assert isinstance(result, PromotionVerified), f"{path.name}: gate 9 did not verify"
