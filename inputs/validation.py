from __future__ import annotations

from fastapi import Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

STUDENT_WORK_PATHS = frozenset({"/ask/stream", "/speech/token", "/live/observe", "/work/read"})


async def validation_error_response(request: Request, error: Exception) -> JSONResponse:
    """FastAPI's 422, without the rejected input on routes that carry student work."""
    assert isinstance(error, RequestValidationError)
    if request.url.path not in STUDENT_WORK_PATHS:
        return await request_validation_exception_handler(request, error)
    without_input = [
        {key: value for key, value in item.items() if key != "input"} for item in error.errors()
    ]
    return await request_validation_exception_handler(
        request, RequestValidationError(without_input)
    )
