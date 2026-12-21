"""GET /materials/section — text of a web-sourced textbook section.

Same harness as test_material_file_url.py: the endpoint's DB read is stubbed
(the real-Postgres coverage of the loader is in
test_web_textbook_indexing.py); what is tested here is the HTTP contract and
that course membership is enforced on the document's own course.
"""

from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from auth import AuthContext


@pytest.fixture
def client_with_server(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "http://localhost:54321")
    monkeypatch.setenv("SUPABASE_API_KEY", "test-key")
    monkeypatch.setenv("SUPABASE_DB_URL", "sqlite+aiosqlite:///:memory:")
    monkeypatch.setenv("OPENAI_API_KEY", "test-openai-key")
    monkeypatch.setenv("TEST_FAKE_OPENAI", "1")

    import server as server

    with TestClient(server.app) as client:
        yield client, server


def _view(**overrides):
    view = {
        "course_id": 7,
        "doc_id": 31,
        "title": "8.2 Demand Functions",
        "section": "8.2",
        "source_url": "https://book.example/textbooks/micro/consumer/demand/cobb_douglas",
        "source_name": "Example Micro",
        "chapter_label": "Chapter 8",
        "chapter_title": "Demand",
        "chunks": [
            {
                "id": 101,
                "heading": "",
                "text": "Spend a fixed share of income on each good.",
                "figure_id": "consumer/demand/opt",
                "graph_url": "https://book.example/graphs/consumer/demand/opt",
                "graph_title": "opt",
            }
        ],
    }
    view.update(overrides)
    return view


def _stub_lookup(monkeypatch, server, view):
    """Signed-in caller + a canned loader result."""

    def _run(coro):
        coro.close()
        return view

    monkeypatch.setattr(server, "run_async", _run)
    monkeypatch.setattr(
        server,
        "_resolve_request_auth",
        lambda _request: AuthContext(user_id="student-1", access_token="t"),
    )


def test_doc_id_is_required_and_bounded(client_with_server):
    client, _server = client_with_server
    assert client.get("/materials/section").status_code == 422
    assert client.get("/materials/section", params={"doc_id": "abc"}).status_code == 422
    assert client.get("/materials/section", params={"doc_id": 0}).status_code == 422
    assert client.get("/materials/section", params={"doc_id": 2**70}).status_code == 422


def test_anonymous_caller_is_rejected_before_any_database_read(client_with_server, monkeypatch):
    """No token → 401 whether or not the document exists: no existence oracle."""
    client, server = client_with_server
    monkeypatch.setattr(
        server, "run_async", lambda coro: pytest.fail("database read before authentication")
    )

    assert client.get("/materials/section", params={"doc_id": 31}).status_code == 401
    assert client.get("/materials/section", params={"doc_id": 999}).status_code == 401


def test_unknown_or_hidden_section_404s_for_a_signed_in_caller(client_with_server, monkeypatch):
    client, server = client_with_server
    _stub_lookup(monkeypatch, server, None)
    monkeypatch.setattr(
        server,
        "_require_course_membership",
        lambda *a, **k: pytest.fail("no course to check membership for"),
    )

    assert client.get("/materials/section", params={"doc_id": 999}).status_code == 404


def test_membership_denial_propagates(client_with_server, monkeypatch):
    client, server = client_with_server
    _stub_lookup(monkeypatch, server, _view())

    def _deny(_request, *, search_space_id: int, role=None):
        assert search_space_id == 7
        raise HTTPException(status_code=403, detail="Forbidden for this course")

    monkeypatch.setattr(server, "_require_course_membership", _deny)

    assert client.get("/materials/section", params={"doc_id": 31}).status_code == 403


def test_happy_path_returns_section_without_course_id(client_with_server, monkeypatch):
    client, server = client_with_server
    _stub_lookup(monkeypatch, server, _view())
    seen: list = []

    def _allow(_request, *, search_space_id: int, role=None):
        seen.append((search_space_id, role))
        return AuthContext(user_id="student-1", access_token="t")

    monkeypatch.setattr(server, "_require_course_membership", _allow)

    resp = client.get("/materials/section", params={"doc_id": 31})

    assert resp.status_code == 200
    body = resp.json()
    assert "course_id" not in body
    assert body == {key: value for key, value in _view().items() if key != "course_id"}
    assert seen == [(7, None)]
