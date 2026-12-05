"""Unit coverage for the Andes -> Apollo classroom seeder."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

import scripts.seed_andes_classroom as seeder
from apollo.persistence.models import Problem
from apollo.schemas.problem import Problem as ProblemSchema
from scripts.seed_andes_classroom import (
    PRODUCTION_PROJECT_REF,
    SCHEMA_VERSION,
    PlannedProblem,
    SeedPlan,
    SeedResult,
    _guard_database_url,
    _node_content,
    _resolve_user_id,
    _slug,
    _upsert_concept,
    _upsert_course,
    _upsert_membership,
    _upsert_problem,
    build_plan,
    main,
    map_to_problem,
)

pytestmark = pytest.mark.unit


def _node(
    node_id: str,
    step: int,
    node_type: str,
    *,
    deps: list[str] | None = None,
) -> dict:
    node = {
        "id": node_id,
        "step": step,
        "type": node_type,
        "name": f"Name {node_id}",
        "body": f"Explanation for {node_id}",
        "deps": deps or [],
        "topic": "mechanics.test",
        "kc_ids": [f"KC-{node_id}"],
        "subtopics": [
            {
                "id": f"{node_id}.s1",
                "text": "Observable part",
                "covered_when": "Student states the observable part.",
            }
        ],
        "weight_structural": 0.25,
        "weight_empirical": 0.25,
        "weight": 0.25,
    }
    if node_type == "equation":
        node["symbolic"] = f"{node_id} - 1"
    return node


def _map(*, problem_id: str = "andes_test_demo", module: str = "Test Module") -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "problem": "TEST1",
        "id": problem_id,
        "title": "Demo",
        "module": module,
        "source": "sanitized fixture",
        "statement": {"text": "Find x from the given system."},
        "answers": [
            {
                "quantity": "x",
                "solver_var": "x",
                "givens": {"a": 2},
            }
        ],
        "nodes": [
            _node("setup", 1, "condition"),
            _node("eq_a", 2, "equation", deps=["setup"]),
            _node("eq_b", 3, "equation", deps=["eq_a"]),
            _node("report", 4, "procedure_step", deps=["eq_b"]),
        ],
        "misconceptions": [{"id": "mc_test", "nodes": ["eq_a"]}],
        "deviations": [],
    }


def _write_map(root: Path, payload: dict, name: str = "TEST1.json") -> Path:
    path = root / name
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def test_map_to_problem_passes_production_problem_and_graph_validators():
    source = _map()
    payload = map_to_problem(source)

    validated = ProblemSchema.model_validate(payload)
    graph = validated.to_kg_graph(attempt_id=17)

    assert payload["problem_text"] == source["statement"]["text"]
    assert payload["given_values"] == {"a": 2.0}
    assert payload["target_unknown"] == "x"
    assert payload["andes"] == source
    assert [step.entry_type for step in validated.reference_solution] == [
        "condition",
        "equation",
        "equation",
        "procedure_step",
    ]
    assert graph.node_index()["eq_a"].content.symbolic == "eq_a - 1"
    assert any(edge.from_node_id == "eq_b" and edge.to_node_id == "report" for edge in graph.edges)
    assert any(edge.from_node_id == "report" and edge.to_node_id == "eq_b" for edge in graph.edges)


def test_build_plan_groups_concepts_by_andes_module(tmp_path):
    _write_map(tmp_path, _map(problem_id="andes_test_one", module="Linear Momentum"), "A.json")
    _write_map(tmp_path, _map(problem_id="andes_test_two", module="Linear Momentum"), "B.json")
    _write_map(tmp_path, _map(problem_id="andes_test_three", module="Fluids"), "C.json")

    plan = build_plan(tmp_path)

    assert plan.concepts == ("fluids", "linear-momentum")
    assert len(plan.problems) == 3
    assert {problem.concept_slug for problem in plan.problems} == {
        "fluids",
        "linear-momentum",
    }


def test_build_plan_rejects_wrong_schema_version(tmp_path):
    payload = _map()
    payload["schema_version"] = "andes-node-map/v1"
    _write_map(tmp_path, payload)

    with pytest.raises(ValueError, match="schema_version"):
        build_plan(tmp_path)


def test_build_plan_rejects_duplicate_problem_ids(tmp_path):
    _write_map(tmp_path, _map(), "A.json")
    _write_map(tmp_path, _map(), "B.json")

    with pytest.raises(ValueError, match="duplicate Andes problem id"):
        build_plan(tmp_path)


def test_build_plan_rejects_missing_directory_and_empty_directory(tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        build_plan(tmp_path / "missing")
    with pytest.raises(ValueError, match="no JSON maps"):
        build_plan(tmp_path)


def test_build_plan_rejects_invalid_json_and_missing_required_field(tmp_path):
    (tmp_path / "bad.json").write_text("{", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid Andes map"):
        build_plan(tmp_path)

    (tmp_path / "bad.json").unlink()
    payload = _map()
    payload["answers"] = []
    _write_map(tmp_path, payload)
    with pytest.raises(ValueError, match="missing non-empty 'answers'"):
        build_plan(tmp_path)


def test_converter_rejects_conflicting_givens_and_unsupported_node_type():
    payload = _map()
    payload["answers"].append({"quantity": "y", "givens": {"a": 3}})
    with pytest.raises(ValueError, match="conflicting values"):
        map_to_problem(payload)

    with pytest.raises(ValueError, match="unsupported Andes node type"):
        _node_content({"type": "definition", "name": "n", "body": "b"}, procedure_order=None)


def test_converter_supports_simplification_and_equation_without_symbolic():
    assert _node_content(
        {"type": "simplification", "name": "Reduce", "body": "Under x"},
        procedure_order=None,
    ) == {"applies_when": "Under x", "transformation": "Reduce"}
    assert (
        _node_content(
            {"type": "equation", "name": "Law", "body": "x equals one"},
            procedure_order=None,
        )["symbolic"]
        == "x equals one"
    )


def test_slug_rejects_punctuation_only():
    with pytest.raises(ValueError, match="derive a slug"):
        _slug(" !!! ")


def test_dry_run_prints_plan_without_database_url(tmp_path, capsys):
    _write_map(tmp_path, _map())

    assert main(["--maps-dir", str(tmp_path), "--dry-run"]) == 0
    output = json.loads(capsys.readouterr().out)
    assert output["problem_count"] == 1
    assert output["course"]["slug"] == "andes-physics-mit-demo"


def test_database_guard_refuses_known_production_project():
    with pytest.raises(ValueError, match="production"):
        _guard_database_url(
            f"postgresql://postgres:secret@db.{PRODUCTION_PROJECT_REF}.supabase.co/postgres"
        )


def test_database_guard_normalizes_sync_postgres_driver():
    guarded = _guard_database_url("postgresql://user:pass@localhost/db")
    assert guarded.startswith("postgresql+asyncpg://")


def _result(value):
    result = MagicMock()
    result.scalar_one_or_none.return_value = value
    return result


def _plan(payload: dict | None = None) -> SeedPlan:
    payload = payload or map_to_problem(_map())
    problem = PlannedProblem("Test Module", "test-module", payload["id"], payload)
    return SeedPlan(
        course_name="Andes Physics (MIT demo)",
        course_slug="andes-physics-mit-demo",
        concepts=("test-module",),
        problems=(problem,),
        enrollments=(("teacher@example.test", "teacher"),),
    )


async def test_course_and_concept_upserts_create_and_update_rows():
    plan = _plan()
    session = MagicMock()
    session.execute = AsyncMock(side_effect=[_result(None), _result(None)])
    session.flush = AsyncMock()

    course = await _upsert_course(session, plan)
    course.id = 10
    concept = await _upsert_concept(
        session, course_id=10, slug="test-module", display_name="Test Module"
    )

    assert course.metadata_["problem_count"] == 1
    assert concept.course_id == 10
    assert concept.description == "Andes physics module: Test Module"
    assert session.add.call_count == 2

    existing_course = course
    existing_concept = concept
    session.execute = AsyncMock(side_effect=[_result(existing_course), _result(existing_concept)])
    session.add.reset_mock()
    assert await _upsert_course(session, plan) is existing_course
    assert (
        await _upsert_concept(session, course_id=10, slug="test-module", display_name="Renamed")
        is existing_concept
    )
    assert existing_concept.display_name == "Renamed"
    session.add.assert_not_called()


async def test_problem_upsert_creates_new_row():
    planned = _plan().problems[0]
    session = MagicMock()
    session.execute = AsyncMock(return_value=_result(None))
    session.flush = AsyncMock()

    problem = await _upsert_problem(session, course_id=101, concept_id=202, planned=planned)

    assert problem.course_id == 101
    assert problem.concept_id == 202
    assert problem.solution_source == "authored"
    session.add.assert_called_once_with(problem)


async def test_user_resolution_and_membership_upserts():
    session = MagicMock()
    session.execute = AsyncMock(return_value=_result("user-1"))
    session.flush = AsyncMock()
    assert await _resolve_user_id(session, "student@example.test") == "user-1"

    session.execute = AsyncMock(return_value=_result(None))
    with pytest.raises(RuntimeError, match="required TEST user"):
        await _resolve_user_id(session, "missing@example.test")

    session.get = AsyncMock(return_value=None)
    await _upsert_membership(session, user_id="user-1", course_id=10, role="student")
    created = session.add.call_args.args[0]
    assert created.role == "student"

    existing = created
    session.get = AsyncMock(return_value=existing)
    session.add.reset_mock()
    await _upsert_membership(session, user_id="user-1", course_id=10, role="teacher")
    assert existing.role == "teacher"
    session.add.assert_not_called()


class _SessionContext:
    def __init__(self, session):
        self.session = session

    async def __aenter__(self):
        return self.session

    async def __aexit__(self, *_args):
        return False


async def test_seed_orchestrates_commit_and_dry_run(monkeypatch):
    plan = _plan()
    session = MagicMock()
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    engine = MagicMock()
    engine.dispose = AsyncMock()
    monkeypatch.setattr(seeder, "build_plan", lambda _root: plan)
    monkeypatch.setattr(seeder, "create_async_engine", lambda _url: engine)
    monkeypatch.setattr(
        seeder,
        "async_sessionmaker",
        lambda *_args, **_kwargs: lambda: _SessionContext(session),
    )
    course = MagicMock(id=10)
    concept = MagicMock(id=20)
    problem = MagicMock(id=30)
    monkeypatch.setattr(seeder, "_upsert_course", AsyncMock(return_value=course))
    monkeypatch.setattr(seeder, "_upsert_concept", AsyncMock(return_value=concept))
    monkeypatch.setattr(seeder, "_upsert_problem", AsyncMock(return_value=problem))
    monkeypatch.setattr(seeder, "_resolve_user_id", AsyncMock(return_value="user-1"))
    monkeypatch.setattr(seeder, "_upsert_membership", AsyncMock())

    committed = await seeder.seed("postgresql+asyncpg://user:pass@localhost/db", maps_dir="ignored")
    assert committed.problem_ids == {plan.problems[0].problem_code: 30}
    session.commit.assert_awaited_once()
    engine.dispose.assert_awaited_once()

    session.commit.reset_mock()
    engine.dispose.reset_mock()
    rolled_back = await seeder.seed(
        "postgresql+asyncpg://user:pass@localhost/db",
        maps_dir="ignored",
        dry_run=True,
    )
    assert rolled_back.dry_run is True
    session.rollback.assert_awaited_once()
    session.commit.assert_not_awaited()
    engine.dispose.assert_awaited_once()


async def test_problem_upsert_reuses_course_problem_code_on_rerun():
    source = _map()
    payload = map_to_problem(source)
    existing = Problem.from_pydantic_payload(
        payload,
        course_id=101,
        concept_id=201,
        tier=2,
        solution_source="authored",
    )
    existing.id = 301
    result = MagicMock()
    result.scalar_one_or_none.return_value = existing
    session = MagicMock()
    session.execute = AsyncMock(return_value=result)
    session.flush = AsyncMock()
    planned = PlannedProblem(
        module="Test Module",
        concept_slug="test-module",
        problem_code=source["id"],
        payload=payload,
    )

    first = await _upsert_problem(session, course_id=101, concept_id=202, planned=planned)
    second = await _upsert_problem(session, course_id=101, concept_id=202, planned=planned)

    assert first is second is existing
    assert existing.id == 301
    assert existing.concept_id == 202
    assert existing.tier == 2
    session.add.assert_not_called()


def test_main_runs_seed_from_environment_and_prints_result(tmp_path, monkeypatch, capsys):
    _write_map(tmp_path, _map())
    result = SeedResult(
        course_id=10,
        concept_ids={"test-module": 20},
        problem_ids={"andes_test_demo": 30},
        problem_count=1,
        skipped=(),
        dry_run=False,
    )
    called = {}

    async def fake_seed(database_url, *, maps_dir, dry_run=False):
        called.update(database_url=database_url, maps_dir=maps_dir, dry_run=dry_run)
        return result

    monkeypatch.setattr(seeder, "seed", fake_seed)
    monkeypatch.setenv("SUPABASE_DB_URL", "postgresql://test.invalid/db")

    assert main(["--maps-dir", str(tmp_path)]) == 0
    assert called["database_url"] == "postgresql://test.invalid/db"
    assert json.loads(capsys.readouterr().out)["course_id"] == 10


def test_main_reports_validation_error(tmp_path, capsys):
    assert main(["--maps-dir", str(tmp_path)]) == 1
    assert "no JSON maps" in capsys.readouterr().err


def test_main_requires_database_url_for_write(tmp_path, monkeypatch):
    _write_map(tmp_path, _map())
    monkeypatch.delenv("SUPABASE_DB_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with pytest.raises(SystemExit):
        main(["--maps-dir", str(tmp_path)])
