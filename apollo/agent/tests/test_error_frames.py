"""The place of a failure is logged as frames only."""

from __future__ import annotations

import re

from apollo.agent.structured_llm import error_frames

_MARKER = "zebra-marker"


def _provider_call(said: str) -> None:
    raise ValueError(f"400 invalid input: {said}")


def _wrapper(said: str) -> None:
    try:
        _provider_call(said)
    except ValueError as exc:
        raise RuntimeError(said) from exc


def _caught(said: str) -> Exception:
    try:
        _wrapper(said)
    except RuntimeError as exc:
        return exc
    raise AssertionError("unreachable")


def test_frames_name_file_line_and_function_of_each_failure_in_the_chain() -> None:
    frames = error_frames(_caught(_MARKER))

    for function in ("_wrapper", "_provider_call"):
        assert re.search(rf"test_error_frames\.py:\d+ {function}\b", frames)


def test_frames_carry_no_message_source_line_or_local_value() -> None:
    frames = error_frames(_caught(_MARKER))

    assert _MARKER not in frames
    assert "invalid input" not in frames
    assert "raise" not in frames
    assert "\n" not in frames


def test_an_exception_that_was_never_raised_has_no_frames() -> None:
    assert error_frames(ValueError(_MARKER)) == "none"


def test_a_cause_cycle_ends() -> None:
    first, second = ValueError(), KeyError()
    first.__cause__, second.__cause__ = second, first

    assert error_frames(first) == "none"
