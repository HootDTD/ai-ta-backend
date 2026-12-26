from __future__ import annotations

import base64

import pytest
from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.testclient import TestClient
from pydantic import BaseModel

import server
from inputs.validation import STUDENT_WORK_PATHS, validation_error_response
from tests.inputs.contract import load_fixture

SECRET = "zebra-quartz-4417"


class Body(BaseModel):
    number: int


def test_a_rejected_sketch_is_not_echoed() -> None:
    body = load_fixture("ask.work-turn.json")
    data_url = f"data:image/png;base64,{base64.b64encode(SECRET.encode()).decode()}"
    body["work"]["sketch"]["data_url"] = data_url
    response = TestClient(server.app).post("/ask/stream", json=body)
    error = {
        "loc": ["body", "work", "sketch", "data_url"],
        "type": "sketch_not_png",
        "msg": "The sketch is not a PNG",
    }
    assert (response.status_code, response.json()) == (422, {"detail": [error]})


def test_malformed_json_is_not_echoed() -> None:
    response = TestClient(server.app).post(
        "/ask/stream",
        content=f'{{"question": {SECRET}',
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 422
    assert [error["type"] for error in response.json()["detail"]] == ["json_invalid"]
    assert SECRET not in response.text


def _with_the_handler(path: str) -> TestClient:
    app = FastAPI()
    app.add_exception_handler(RequestValidationError, validation_error_response)

    @app.post(path)
    def route(body: Body) -> None: ...

    return TestClient(app)


@pytest.mark.parametrize("path", sorted(STUDENT_WORK_PATHS))
def test_every_route_that_takes_student_work_is_covered(path: str) -> None:
    [error] = _with_the_handler(path).post(path, json={"number": SECRET}).json()["detail"]
    assert (error["loc"], error["type"], error["msg"][:5]) == (
        ["body", "number"],
        "int_parsing",
        "Input",
    )
    assert "input" not in error


def test_other_routes_keep_the_default_body() -> None:
    response = _with_the_handler("/ask").post("/ask", json={"number": SECRET})
    [error] = response.json()["detail"]
    assert (error["input"], error["msg"][:5]) == (SECRET, "Input")
