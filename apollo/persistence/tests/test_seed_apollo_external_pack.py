"""External Apollo pack seeding stays course-explicit and fail-closed."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

import scripts.seed_apollo_concept_registry as registry
import scripts.seed_apollo_learner_model as learner_model
from apollo.provisioning.promotion_lint import ALL_PROMOTION_GATES, PromotionVerified


@pytest.fixture(autouse=True)
def _treat_test_tmp_as_external(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """The sandbox's writable pytest temp lives under the checkout."""
    monkeypatch.setattr(registry, "_CHECKOUT_ROOT", (tmp_path / "other_checkout").resolve())


def _make_pack(root: Path, problems: list[dict | str]) -> Path:
    pack = root / "invented_subject"
    concept = pack / "concepts" / "invented_concept"
    problem_dir = concept / "problems"
    problem_dir.mkdir(parents=True)
    (concept / "canonical_symbols.json").write_text(
        json.dumps({"symbols": ["x"]}), encoding="utf-8"
    )
    (concept / "normalization_map.json").write_text("{}", encoding="utf-8")
    for index, payload in enumerate(problems, start=1):
        text = payload if isinstance(payload, str) else json.dumps(payload)
        (problem_dir / f"problem_{index:02d}.json").write_text(text, encoding="utf-8")
    return pack


def _schema_valid_problem() -> dict:
    return {
        "id": "invented_01",
        "concept_id": "invented_concept",
        "difficulty": "intro",
        "problem_text": "Determine the requested result.",
        "given_values": {"x": 1.0},
        "target_unknown": "x",
        "reference_solution": [
            {
                "step": 1,
                "entry_type": "definition",
                "id": "definition_result",
                "content": {"term": "result", "meaning": "the requested result"},
                "depends_on": [],
                "entity_key": "def.result",
            }
        ],
    }


def _answer_checked_problem(value: int | float = 6) -> dict[str, Any]:
    return {
        "id": "invented_answer_check",
        "concept_id": "invented_concept",
        "difficulty": "intro",
        "problem_text": "Determine the requested result.",
        "given_values": {},
        "target_unknown": "x",
        "declared_paths": [["relation", "solve"]],
        "reference_solution": [
            {
                "step": 1,
                "id": "relation",
                "entry_type": "equation",
                "entity_key": "eq.relation",
                "depends_on": [],
                "content": {"symbolic": "x - 6", "label": "invented relation"},
            },
            {
                "step": 2,
                "id": "solve",
                "entry_type": "procedure_step",
                "entity_key": "proc.solve",
                "depends_on": ["relation"],
                "content": {
                    "order": 1,
                    "action": "solve the relation",
                    "purpose": "obtain the requested result",
                    "uses_equations": ["relation"],
                },
            },
        ],
        "answer_check": {"value": value, "helpers": ["2 = 1 + 1"]},
    }


def test_pack_inside_checkout_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / "checkout"
    pack = _make_pack(checkout, [])
    monkeypatch.setattr(registry, "_CHECKOUT_ROOT", checkout.resolve())

    with pytest.raises(registry.SeedInputError, match="public git checkout"):
        registry._external_pack_dir(pack)


def test_subject_defaults_to_external_folder_and_scans_only_that_pack(tmp_path: Path) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])

    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)

    assert [(subject, concept) for subject, concept, *_ in discovered] == [
        ("invented_subject", "invented_concept")
    ]
    assert discovered[0][3][0]["code"] == "invented_01"


def test_validation_lists_every_problem_failure(tmp_path: Path) -> None:
    pack = _make_pack(tmp_path, ["not json", {"id": "missing_required_fields"}])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)

    with pytest.raises(registry.PackValidationError) as raised:
        registry._validate_pack(discovered)

    message = str(raised.value)
    assert "problem_01.json: JSON:" in message
    assert "problem_02.json: production Problem schema:" in message
    assert "wrote nothing" in message


def test_validation_calls_all_existing_promotion_gates(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)
    seen: list[frozenset[int] | set[int]] = []
    monkeypatch.setattr(
        registry,
        "validate_reference_graph",
        lambda graph: SimpleNamespace(ok=True, errors=[]),
    )

    def fake_lint(graph, **kwargs):
        seen.append(kwargs["active_gates"])
        return PromotionVerified(ok=True, failed_gate=None, diagnostic="")

    monkeypatch.setattr(registry, "run_promotion_lint", fake_lint)

    report = registry._validate_pack(discovered)

    assert seen == [ALL_PROMOTION_GATES]
    assert report == {"problems": 1, "gates_run": 9, "gates_skipped": 0}


def test_cli_requires_course_id_with_pack(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    pack = _make_pack(tmp_path, [])

    result = registry.main(["--database-url", "unused", "--pack-dir", str(pack)])

    assert result == 2
    assert "--pack-dir requires --course-id" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_external_dry_run_stops_before_upserts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    monkeypatch.setattr(
        registry,
        "_validate_pack",
        lambda discovered: {"problems": 1, "gates_run": 9, "gates_skipped": 0},
    )

    class FakeResult:
        def scalar_one_or_none(self):
            return SimpleNamespace(id=17, name="Invented Course", slug="invented-course")

    class FakeSession:
        async def execute(self, statement):
            return FakeResult()

        async def rollback(self):
            return None

    class SessionContext:
        async def __aenter__(self):
            return FakeSession()

        async def __aexit__(self, exc_type, exc, traceback):
            return None

    class FakeEngine:
        async def dispose(self):
            return None

    monkeypatch.setattr(registry, "create_async_engine", lambda *args, **kwargs: FakeEngine())
    monkeypatch.setattr(registry, "async_sessionmaker", lambda *args, **kwargs: SessionContext)

    async def forbidden_upsert(*args, **kwargs):
        raise AssertionError("dry-run must not upsert")

    monkeypatch.setattr(registry, "_upsert_concept", forbidden_upsert)
    monkeypatch.setattr(registry, "_upsert_problem", forbidden_upsert)

    stats = await registry.seed_external_pack(
        "postgresql+asyncpg://unused",
        pack_dir=pack,
        course_id=17,
        dry_run=True,
    )

    assert stats == {"subjects": 1, "concepts": 1, "problems": 1}


def test_external_pack_path_errors_and_empty_pack(tmp_path: Path) -> None:
    with pytest.raises(registry.SeedInputError, match="not a directory"):
        registry._external_pack_dir(tmp_path / "missing")
    plain_dir = tmp_path / "plain"
    plain_dir.mkdir()
    with pytest.raises(registry.SeedInputError, match="must contain a concepts"):
        registry._external_pack_dir(plain_dir)
    empty = tmp_path / "empty"
    (empty / "concepts" / ".ignored").mkdir(parents=True)
    (empty / "concepts" / "README.txt").write_text("not a concept", encoding="utf-8")
    with pytest.raises(registry.SeedInputError, match="no concept directories"):
        registry._scan_pack(empty, "invented_subject")


def test_legacy_scan_still_reads_its_registry_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    monkeypatch.setattr(registry, "_REGISTRY_ROOT", tmp_path)

    discovered = registry._scan_registry()

    assert discovered[0][0] == pack.name
    assert discovered[0][3][0]["code"] == "invented_01"


def test_validation_aggregates_reference_and_lint_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)
    discovered[0][2]["normalization_map"] = []
    discovered[0][2]["canonical_symbols"] = []
    monkeypatch.setattr(
        registry,
        "validate_reference_graph",
        lambda graph: SimpleNamespace(ok=False, errors=["missing path"]),
    )
    monkeypatch.setattr(
        registry,
        "run_promotion_lint",
        lambda graph, **kwargs: SimpleNamespace(ok=False, diagnostic="gate 4 failed"),
    )

    with pytest.raises(registry.PackValidationError) as raised:
        registry._validate_pack(discovered)

    assert "reference graph: missing path" in str(raised.value)
    assert "gate 4 failed" in str(raised.value)


def test_validation_requires_gate_nine_verification(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)
    monkeypatch.setattr(
        registry,
        "validate_reference_graph",
        lambda graph: SimpleNamespace(ok=True, errors=[]),
    )
    monkeypatch.setattr(
        registry,
        "run_promotion_lint",
        lambda graph, **kwargs: SimpleNamespace(ok=True, diagnostic=""),
    )

    with pytest.raises(registry.PackValidationError, match="gate 9 did not run"):
        registry._validate_pack(discovered)


def test_answer_check_passes_without_mutating_source(tmp_path: Path) -> None:
    pack = _make_pack(tmp_path, [_answer_checked_problem()])
    concept = pack / "concepts" / "invented_concept"
    (concept / "canonical_symbols.json").write_text(
        json.dumps({"symbols": ["x", "y"]}), encoding="utf-8"
    )
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)
    source = discovered[0][3][0]["payload"]
    before = copy.deepcopy(source)

    report = registry._validate_pack(discovered)

    assert report == {"problems": 1, "gates_run": 9, "gates_skipped": 0}
    assert source == before
    checked = registry._answer_check_graph(source, 6, ["2 = 1 + 1"])
    assert checked["reference_solution"][1]["content"]["uses_equations"] == [
        "relation",
        "answer_check_0",
    ]


def test_answer_check_rejects_wrong_value(tmp_path: Path) -> None:
    pack = _make_pack(tmp_path, [_answer_checked_problem(7)])
    concept = pack / "concepts" / "invented_concept"
    (concept / "canonical_symbols.json").write_text(
        json.dumps({"symbols": ["x", "y"]}), encoding="utf-8"
    )
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)

    with pytest.raises(registry.PackValidationError, match=r"answer_check: gate 9: refuted"):
        registry._validate_pack(discovered)


def test_answer_check_reports_missing_declared_path(tmp_path: Path) -> None:
    problem = _answer_checked_problem()
    problem.pop("declared_paths")
    pack = _make_pack(tmp_path, [problem])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)

    with pytest.raises(registry.PackValidationError, match="requires .* declared path"):
        registry._validate_pack(discovered)


def test_answer_check_uses_collision_safe_temporary_ids() -> None:
    problem = _answer_checked_problem()
    problem["reference_solution"][0]["id"] = "answer_check_0"
    problem["reference_solution"][0]["entity_key"] = "eq.answer_check_0"
    problem["reference_solution"][1]["depends_on"] = ["answer_check_0"]
    problem["reference_solution"][1]["content"]["uses_equations"] = ["answer_check_0"]
    problem["declared_paths"][0][0] = "answer_check_0"

    checked = registry._answer_check_graph(problem, 6, ["2 = 1 + 1"])

    assert checked["reference_solution"][-2]["id"] == "answer_check_0_1"


@pytest.mark.parametrize(
    "answer_check",
    [
        None,
        {"value": 6},
        {"value": True, "helpers": []},
        {"value": "6", "helpers": []},
        {"value": 6, "helpers": "y = 3"},
        {"value": 6, "helpers": [""]},
        {"value": 6, "helpers": [], "extra": "hidden"},
    ],
)
def test_malformed_answer_check_is_rejected(tmp_path: Path, answer_check: object) -> None:
    problem = _answer_checked_problem()
    problem["answer_check"] = answer_check
    pack = _make_pack(tmp_path, [problem])
    discovered = registry._scan_pack(registry._external_pack_dir(pack), pack.name)

    with pytest.raises(registry.PackValidationError, match="answer_check:"):
        registry._validate_pack(discovered)


@pytest.mark.asyncio
async def test_answer_check_is_stripped_from_insert_and_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    class ExistingRow:
        def apply_pydantic_payload(self, payload: dict[str, Any]) -> None:
            captured.append(payload)

    class FakeResult:
        def __init__(self, row: object | None) -> None:
            self.row = row

        def scalar_one_or_none(self) -> object | None:
            return self.row

    class FakeSession:
        def __init__(self) -> None:
            self.rows = iter([None, ExistingRow()])

        async def execute(self, statement: object) -> FakeResult:
            return FakeResult(next(self.rows))

        def add(self, row: object) -> None:
            return None

    def fake_from_payload(payload: dict[str, Any], **kwargs: object) -> object:
        captured.append(payload)
        return object()

    monkeypatch.setattr(registry.Problem, "from_pydantic_payload", staticmethod(fake_from_payload))
    session = cast(Any, FakeSession())
    payload = _answer_checked_problem()
    for _ in range(2):
        await registry._upsert_problem(
            session,
            concept_id=1,
            course_id=2,
            problem_code="invented_answer_check",
            difficulty="intro",
            payload=payload,
        )

    assert len(captured) == 2
    assert all("answer_check" not in written for written in captured)
    assert "answer_check" in payload


def test_cli_rejects_external_only_options_without_pack(capsys: pytest.CaptureFixture[str]) -> None:
    result = registry.main(["--database-url", "unused", "--expect-course-slug", "invented"])

    assert result == 2
    assert "requires --pack-dir" in capsys.readouterr().err


def test_cli_dispatches_legacy_and_external_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pack = _make_pack(tmp_path, [])

    async def fake_legacy(database_url: str, **kwargs):
        assert kwargs == {"dry_run": False, "subject_slug": None, "course_id": None}
        return {"subjects": 1, "concepts": 1, "problems": 0}

    async def fake_external(database_url: str, **kwargs):
        assert kwargs["course_id"] == 17
        return {"subjects": 1, "concepts": 1, "problems": 0}

    monkeypatch.setattr(registry, "seed", fake_legacy)
    monkeypatch.setattr(registry, "seed_external_pack", fake_external)

    assert registry.main(["--database-url", "unused"]) == 0
    assert (
        registry.main(["--database-url", "unused", "--pack-dir", str(pack), "--course-id", "17"])
        == 0
    )
    assert capsys.readouterr().out.count("seeded:") == 2


def test_cli_reports_seed_input_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pack = _make_pack(tmp_path, [])

    async def refused(*args, **kwargs):
        raise registry.SeedInputError("refused target")

    monkeypatch.setattr(registry, "seed_external_pack", refused)

    assert (
        registry.main(["--database-url", "unused", "--pack-dir", str(pack), "--course-id", "17"])
        == 2
    )
    assert "refused target" in capsys.readouterr().err


@pytest.mark.asyncio
async def test_upsert_concept_populates_existing_row() -> None:
    row = SimpleNamespace(id=23)

    class FakeResult:
        def scalar_one_or_none(self):
            return row

    class FakeSession:
        async def execute(self, statement):
            return FakeResult()

        async def flush(self):
            return None

    result = await registry._upsert_concept(
        cast(Any, FakeSession()),
        course_id=17,
        subject_slug="invented_subject",
        slug="invented_concept",
        payloads={
            "canonical_symbols": {"symbols": ["x"], "description": {"x": "result"}},
            "normalization_map": {},
            "parser_prompt_template": "Parse {{concept_name}}.",
            "solver_hints": {},
            "forbidden_named_laws": {"named_laws": ["invented law"]},
        },
    )

    assert result == 23
    assert row.canonical_symbols == ["x"]
    assert row.forbidden_named_laws == ["invented law"]


def test_learner_model_pack_dir_builds_external_concept_path(tmp_path: Path) -> None:
    pack = _make_pack(tmp_path, [])

    assert learner_model._concept_dir("ignored", "invented_concept", pack) == (
        pack / "concepts" / "invented_concept"
    )


@pytest.mark.asyncio
async def test_external_seed_rejects_unknown_and_mismatched_courses_then_writes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [_schema_valid_problem()])
    monkeypatch.setattr(
        registry,
        "_validate_pack",
        lambda discovered: {"problems": 1, "gates_run": 9, "gates_skipped": 0},
    )
    state: dict[str, Any] = {"course": None, "commits": 0, "concepts": 0, "problems": 0}

    class FakeResult:
        def scalar_one_or_none(self):
            return state["course"]

    class FakeSession:
        async def execute(self, statement):
            return FakeResult()

        async def commit(self):
            state["commits"] += 1

    class SessionContext:
        async def __aenter__(self):
            return FakeSession()

        async def __aexit__(self, exc_type, exc, traceback):
            return None

    class FakeEngine:
        async def dispose(self):
            return None

    async def fake_concept(*args, **kwargs):
        state["concepts"] += 1
        return 29

    async def fake_problem(*args, **kwargs):
        state["problems"] += 1

    monkeypatch.setattr(registry, "create_async_engine", lambda *args, **kwargs: FakeEngine())
    monkeypatch.setattr(registry, "async_sessionmaker", lambda *args, **kwargs: SessionContext)
    monkeypatch.setattr(registry, "_upsert_concept", fake_concept)
    monkeypatch.setattr(registry, "_upsert_problem", fake_problem)

    with pytest.raises(registry.SeedInputError, match="does not exist"):
        await registry.seed_external_pack("unused", pack_dir=pack, course_id=17)

    state["course"] = SimpleNamespace(id=17, name="Invented Course", slug="other-course")
    with pytest.raises(registry.SeedInputError, match="expected 'invented-course'"):
        await registry.seed_external_pack(
            "unused",
            pack_dir=pack,
            course_id=17,
            expect_course_slug="invented-course",
        )

    state["course"] = SimpleNamespace(id=17, name="Invented Course", slug="invented-course")
    stats = await registry.seed_external_pack(
        "unused",
        pack_dir=pack,
        course_id=17,
        expect_course_slug="invented-course",
    )

    assert stats == {"subjects": 1, "concepts": 1, "problems": 1}
    assert (state["concepts"], state["problems"], state["commits"]) == (1, 1, 1)

    pinned_slug = registry._COURSE_PINNED_SUBJECTS["intermediate_micro"]
    state["course"] = SimpleNamespace(id=17, name="Pinned Course", slug=pinned_slug)
    with pytest.raises(registry.SeedInputError, match="reserved for subject"):
        await registry.seed_external_pack("unused", pack_dir=pack, course_id=17)
    assert state["commits"] == 1
    await registry.seed_external_pack(
        "unused", pack_dir=pack, course_id=17, subject_slug="intermediate_micro"
    )
    assert state["commits"] == 2

    state["course"] = SimpleNamespace(id=17, name="Invented Course", slug="invented-course")
    with pytest.raises(registry.SeedInputError, match="pinned to course"):
        await registry.seed_external_pack(
            "unused", pack_dir=pack, course_id=17, subject_slug="intermediate_micro"
        )
    assert state["commits"] == 2


@pytest.mark.asyncio
async def test_learner_seed_resolves_external_pack_before_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [])
    seen: dict[str, object] = {}

    class FakeSession:
        async def commit(self):
            return None

    class SessionContext:
        async def __aenter__(self):
            return FakeSession()

        async def __aexit__(self, exc_type, exc, traceback):
            return None

    class FakeEngine:
        async def dispose(self):
            return None

    async def fake_resolve(session, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(learner_model, "create_async_engine", lambda *args, **kwargs: FakeEngine())
    monkeypatch.setattr(learner_model, "async_sessionmaker", lambda *args, **kwargs: SessionContext)
    monkeypatch.setattr(learner_model, "_resolve_concepts", fake_resolve)

    await learner_model.seed("unused", pack_dir=pack, search_space_id=7)

    assert seen["subject_slug"] == "invented_subject"
    assert seen["pack_dir"] == pack.resolve()


@pytest.mark.asyncio
async def test_learner_prereq_insert_path() -> None:
    added: list[object] = []

    class FakeResult:
        def scalar_one_or_none(self):
            return None

    class FakeSession:
        async def execute(self, statement):
            return FakeResult()

        def add(self, value):
            added.append(value)

        async def flush(self):
            return None

    result = await learner_model._insert_prereqs(
        cast(Any, FakeSession()),
        {"from": 1, "to": 2},
        [("from", "to")],
        17,
    )

    assert result == (1, 0)
    assert len(added) == 1


def test_learner_cli_parses_pack_option_before_missing_database(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pack = _make_pack(tmp_path, [])
    monkeypatch.delenv("DATABASE_URL", raising=False)

    assert learner_model.main(["--pack-dir", str(pack)]) == 2
    assert "pass --database-url" in capsys.readouterr().err


def test_learner_cli_uses_pack_folder_as_default_subject(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    pack = _make_pack(tmp_path, [])
    captured: dict[str, object] = {}

    async def fake_seed(database_url: str, **kwargs):
        captured.update(kwargs)
        return {}

    monkeypatch.setattr(learner_model, "seed", fake_seed)

    assert (
        learner_model.main(["--database-url", "unused", "--pack-dir", str(pack), "--dry-run"]) == 0
    )
    assert captured["subject_slug"] is None
    assert captured["pack_dir"] == str(pack)


@pytest.mark.asyncio
async def test_learner_seed_external_pack_requires_explicit_course(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="requires --search-space-id"):
        await learner_model.seed("unused", pack_dir=tmp_path)
