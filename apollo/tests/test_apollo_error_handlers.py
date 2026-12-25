"""Apollo resolution error -> HTTP handlers.

NOTE on location: ``apollo/api.py`` is a MODULE file, not a package, so an
``apollo/api/tests/`` directory cannot exist. ``apollo/tests/`` is the api-test
home (``test_errors.py`` / ``test_api_auth.py`` live here) and is in scope.

Builds a minimal FastAPI app, registers the Apollo exception handlers, mounts one
route per error, and drives it via ``TestClient`` (no DB, no network). Pins the
HTTP status + the ``_err_payload`` shape (``error_code`` + ``message`` + the
listed extras) for each of the five WU-4C1 errors, plus a registration check.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from apollo.api import register_exception_handlers
from apollo.errors import (
    CoverageGradingError,
    ResolutionInvalidOutputError,
    ResolutionUnavailableError,
    TranscriptAuditUnavailableError,
)

pytestmark = pytest.mark.unit


def _app() -> FastAPI:
    app = FastAPI()
    register_exception_handlers(app)

    @app.get("/raise/resolution_unavailable")
    def _r1():
        raise ResolutionUnavailableError(stage="write_resolves_to", last_error="boom")

    @app.get("/raise/transcript_audit_unavailable")
    def _r2():
        raise TranscriptAuditUnavailableError(last_error="timeout")

    @app.get("/raise/resolution_invalid_output")
    def _r3():
        raise ResolutionInvalidOutputError(
            returned_key="hallucinated", allowed_keys=("a", "b", "c")
        )

    @app.get("/raise/coverage_grading")
    def _r4():
        raise CoverageGradingError(
            stage="transcript_adjudication",
            last_error="BadRequestError('zebra-marker')",
        )

    return app


def test_coverage_grading_failed_503_does_not_return_provider_error_text():
    r = TestClient(_app(), raise_server_exceptions=False).get("/raise/coverage_grading")
    assert r.status_code == 503
    assert r.json() == {
        "error_code": "coverage_grading_failed",
        "message": "Grading is temporarily unavailable. Please try again in a moment.",
        "stage": "transcript_adjudication",
    }


def test_resolution_unavailable_503():
    r = TestClient(_app(), raise_server_exceptions=False).get("/raise/resolution_unavailable")
    assert r.status_code == 503
    body = r.json()
    assert body["error_code"] == "resolution_unavailable"
    assert body["stage"] == "write_resolves_to"
    assert set(body) == {"error_code", "message", "stage"}


def test_transcript_audit_unavailable_503():
    r = TestClient(_app(), raise_server_exceptions=False).get("/raise/transcript_audit_unavailable")
    assert r.status_code == 503
    body = r.json()
    assert body["error_code"] == "transcript_audit_unavailable"
    assert body["stage"] == "transcript_audit"
    assert set(body) == {"error_code", "message", "stage"}


def test_resolution_invalid_output_500():
    r = TestClient(_app(), raise_server_exceptions=False).get("/raise/resolution_invalid_output")
    assert r.status_code == 500
    body = r.json()
    assert body["error_code"] == "resolution_invalid_output"
    assert body["returned_key"] == "hallucinated"
    # bounded payload: the COUNT, not the full key list
    assert body["allowed_key_count"] == 3
    assert "allowed_keys" not in body


def test_resolution_errors_registered():
    app = _app()
    for exc in (
        ResolutionUnavailableError,
        TranscriptAuditUnavailableError,
        ResolutionInvalidOutputError,
    ):
        assert exc in app.exception_handlers
